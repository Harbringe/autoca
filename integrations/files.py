"""Any file a client sends, as the one document shape the readers already know.

Bank statements and invoices arrive as PDFs, but also as Excel sheets, CSVs, Word files and photos or scans of paper. This
module sniffs what a file *really* is (from its bytes, never its name or declared type) and turns it into a
:class:`~integrations.pdf.base.PdfDocument`, so every reader above it works unchanged:

* a PDF goes through the configured PDF adapter, as before;
* an Excel sheet, a CSV or a Word file is born-digital text: each sheet or table becomes a table of cells, which is exactly
  what a ruled bank-statement PDF yields, so the statement reader and its balance proof apply as they are;
* a photo or scan has no text. It becomes pages with none, plus the page images, and is read by the vision model, which
  copies and never decides, and whose reading is proved the same way (see ``banking/scan.py`` and ``ledger/invoice_vision``).

Nothing here trusts the file. Spreadsheets and Word files are zip archives, so their declared uncompressed size is checked
before anything is opened; XML is parsed with ``defusedxml``; images have a pixel ceiling; rows and pages are capped.
"""

from __future__ import annotations

import csv
import datetime
import io
import re
import zipfile
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser

from integrations.pdf.base import (
    PdfDocument,
    PdfExtractionError,
    PdfPage,
    PdfPasswordIncorrect,
    PdfPasswordRequired,
    normalise_table,
)

#: What a person may send. The words are for messages.
ACCEPTED = "PDF, Excel (.xlsx, .xlsm, .xls), CSV, Word (.docx), or an image (JPG, PNG, WEBP, TIFF)"

MAX_UNCOMPRESSED_BYTES = 120 * 1024 * 1024
MAX_ROWS = 100_000
MAX_COLUMNS = 60
MAX_SHEETS = 40
MAX_IMAGE_PIXELS = 60_000_000
MAX_IMAGE_SIDE = 2200
MAX_IMAGE_PAGES = 40

PDF, XLSX, XLS, DOCX, CSV, IMAGE = "pdf", "xlsx", "xls", "docx", "csv", "image"
#: A web page, or Excel 2003's XML, which many banks' "Excel" download really is; and an Office file locked with a password.
HTML, SHEET_XML, LOCKED = "html", "sheet_xml", "locked"
#: Times a password is hashed to open a file: Office writes 100,000. The file states it, so an absurd figure is refused, not obeyed.
MAX_PASSWORD_ROUNDS = 1_000_000
#: How an old Office file starts, and the name (UTF-16) its directory gives an Excel workbook, which a Word .doc does not have.
_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_XLS_STREAMS = ("Workbook".encode("utf-16-le"), "Book".encode("utf-16-le"))
#: A .xlsx or .docx saved with a password is wrapped in the old container, under this name.
_LOCKED_STREAM = "EncryptedPackage".encode("utf-16-le")
_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP", "GIF", "TIFF", "BMP"}


class UnsupportedFileError(PdfExtractionError):
    """The file is not one of the kinds that can be read. The message says what to send instead."""


@dataclass(frozen=True)
class LoadedFile:
    kind: str
    document: PdfDocument
    #: One PNG per page, for a photo or scan; ``None`` otherwise (a PDF is drawn later, only if it turns out to be a scan).
    images: list[bytes] | None
    extension: str
    content_type: str

    @property
    def is_image(self) -> bool:
        return self.kind == IMAGE


_TYPES = {
    PDF: ("pdf", "application/pdf"),
    XLSX: ("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    XLS: ("xls", "application/vnd.ms-excel"),
    DOCX: ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    CSV: ("csv", "text/csv"),
    # Kept under the name it came with, and never as a web page: a stored file must not be able to run in anyone's browser.
    HTML: ("xls", "application/vnd.ms-excel"),
    SHEET_XML: ("xls", "application/vnd.ms-excel"),
    IMAGE: ("png", "image/png"),
}


def sniff(data: bytes, filename: str = "") -> str | None:
    """What the file is, from its bytes. ``None`` when it is none of the readable kinds.

    The name is used only to tell a CSV from other text, because a CSV has no signature of its own.
    """
    head = data[:16]
    if head.startswith(b"%PDF"):
        return PDF
    if head.startswith(b"PK\x03\x04"):
        try:
            names = set(zipfile.ZipFile(io.BytesIO(data)).namelist())
        except zipfile.BadZipFile:
            return None
        if "word/document.xml" in names:
            return DOCX
        if "xl/workbook.xml" in names:
            return XLSX
        return None
    if _is_image(head):
        return IMAGE
    if head.startswith(_OLE):
        if _LOCKED_STREAM in data:
            return LOCKED
        return XLS if any(name in data for name in _XLS_STREAMS) else None
    lower = filename.lower()
    if lower.endswith((".csv", ".txt")) and _looks_like_text(data):
        return CSV
    if _is_markup(data) and lower.endswith(".xls"):  # only under this name: one kept as .html would be served as a web page
        if b"urn:schemas-microsoft-com:office:spreadsheet" in data[:4096]:
            return SHEET_XML
        return HTML if b"<table" in data.lower() else None
    if lower.endswith(".xls") and _looks_like_text(data) and not _is_markup(data):
        return CSV  # several banks' "Excel" download is tab-separated text under an Excel name
    return None


def _is_image(head: bytes) -> bool:
    return (
        head.startswith(b"\xff\xd8\xff")  # JPEG
        or head.startswith(b"\x89PNG\r\n\x1a\n")
        or (head.startswith(b"RIFF") and head[8:12] == b"WEBP")
        or head.startswith((b"GIF87a", b"GIF89a"))
        or head.startswith((b"II*\x00", b"MM\x00*"))  # TIFF
        or head.startswith(b"BM")
    )


def _looks_like_text(data: bytes) -> bool:
    sample = data[:4096]
    return b"\x00" not in sample


def _is_markup(data: bytes) -> bool:
    return data[:512].lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<")


def describe_refusal(data: bytes, filename: str = "") -> str:
    """Why a file that sniffed as nothing cannot be read, in words that say what to do."""
    lower = filename.lower()
    if lower.endswith(".xls"):
        return "This .xls file holds no table that can be read. Open it in Excel, save it as .xlsx, then upload that."
    if lower.endswith(".doc") or data.startswith(_OLE[:4]):
        return "This is an old-format Word file (.doc). Open it and save it as .docx or as PDF, then upload that."
    if lower.endswith((".heic", ".heif")):
        return "HEIC photos cannot be read. Export the photo as JPG or PNG, or print it to PDF, then upload that."
    return f"This file type cannot be read. Send a {ACCEPTED}."


def load(data: bytes, filename: str = "", password: str | None = None) -> LoadedFile:
    """Read ``data`` into a :class:`LoadedFile`, or raise :class:`UnsupportedFileError` / ``PdfExtractionError``.

    ``password`` opens a locked PDF for this call only. Nothing keeps it, and the file is stored as it came, still locked.
    """
    kind = sniff(data, filename)
    if kind is None:
        raise UnsupportedFileError(describe_refusal(data, filename))
    if kind == LOCKED:
        # Only this reading is of the opened copy. The caller stores the bytes it was sent, still locked.
        return load(_unlock(data, password), filename)
    extension, content_type = _TYPES[kind]
    if kind == PDF:
        from integrations.registry import get_pdf

        adapter = get_pdf()
        document = adapter.extract(data, password) if password else adapter.extract(data)
        images = None
        if password and not document.has_text_layer:
            # A locked scan: its page images are made now, while the password is to hand, so the model reads these and nothing
            # later needs the password. They exist in memory for the length of the call.
            # No more pages than the model will be given (plus one, so the caller's own page limit still sees "too many").
            from django.conf import settings

            from banking.scan import render_pages

            images = render_pages(data, password=password, count=int(settings.VISION_MAX_PAGES) + 1)
        return LoadedFile(PDF, document, images, extension, content_type)
    if kind == XLSX:
        return LoadedFile(XLSX, _read_xlsx(data), None, extension, content_type)
    if kind == XLS:
        return LoadedFile(XLS, _read_xls(data, password), None, extension, content_type)
    if kind == HTML:
        return LoadedFile(HTML, _read_html(data), None, extension, content_type)
    if kind == SHEET_XML:
        return LoadedFile(SHEET_XML, _read_sheet_xml(data), None, extension, content_type)
    if kind == DOCX:
        return LoadedFile(DOCX, _read_docx(data), None, extension, content_type)
    if kind == CSV:
        return LoadedFile(CSV, _read_csv(data), None, extension, content_type)
    images = _read_images(data)
    pages = tuple(PdfPage(page_number=i + 1) for i in range(len(images)))
    return LoadedFile(IMAGE, PdfDocument(engine="image", page_count=len(pages), pages=pages), images, extension, content_type)


# ---------------------------------------------------------------------------
# Zip archives: check the size they claim before opening anything
# ---------------------------------------------------------------------------


def _guard_zip(data: bytes) -> zipfile.ZipFile:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise PdfExtractionError("This file is damaged and could not be opened.") from exc
    if sum(info.file_size for info in archive.infolist()) > MAX_UNCOMPRESSED_BYTES:
        raise PdfExtractionError("This file is far larger than it looks once opened, so it was refused.")
    return archive


# ---------------------------------------------------------------------------
# Cells as the strings a statement reader expects
# ---------------------------------------------------------------------------


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime.datetime):
        return value.strftime("%d-%m-%Y") if value.time() == datetime.time(0) else value.strftime("%d-%m-%Y %H:%M")
    if isinstance(value, datetime.date):
        return value.strftime("%d-%m-%Y")
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        try:
            number = Decimal(repr(value))
        except InvalidOperation:
            return str(value)
        shown = format(number, "f")
        if "." in shown and len(shown.split(".")[1]) <= 2:
            return f"{number:.2f}"
        return shown
    return " ".join(str(value).split())


def _page_of(number: int, rows: list[list[str]]) -> PdfPage:
    rows = [row for row in rows if any(cell for cell in row)]
    text = "\n".join("  ".join(cell for cell in row if cell) for row in rows)
    return PdfPage(page_number=number, text=text, tables=(normalise_table(rows),) if rows else ())


def _document(engine: str, pages: list[PdfPage]) -> PdfDocument:
    if not pages:
        pages = [PdfPage(page_number=1)]
    return PdfDocument(engine=engine, page_count=len(pages), pages=tuple(pages))


# ---------------------------------------------------------------------------
# Excel, CSV
# ---------------------------------------------------------------------------


def _read_xlsx(data: bytes) -> PdfDocument:
    _guard_zip(data)
    from openpyxl import load_workbook

    try:
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:  # openpyxl raises many types for a bad workbook
        raise PdfExtractionError("This Excel file could not be opened.") from exc
    pages: list[PdfPage] = []
    try:
        for sheet in book.worksheets[:MAX_SHEETS]:
            rows: list[list[str]] = []
            for index, raw in enumerate(sheet.iter_rows(values_only=True)):
                if index >= MAX_ROWS:
                    raise PdfExtractionError(f"A sheet has more than {MAX_ROWS:,} rows. Send one statement at a time.")
                row = [_cell(v) for v in raw[:MAX_COLUMNS]]
                while row and not row[-1]:
                    row.pop()
                rows.append(row)
            page = _page_of(len(pages) + 1, rows)
            if page.has_text:
                pages.append(page)
    finally:
        book.close()
    return _document("xlsx", pages)


def _unlock(data: bytes, password: str | None) -> bytes:
    """An Office file opened with its password, in memory, for this call only."""
    if not password:
        raise PdfPasswordRequired("This file is password-protected. Enter its password to read it.")
    import msoffcrypto
    import olefile

    try:
        with olefile.OleFileIO(io.BytesIO(data)) as container:
            described = container.openstream("EncryptionInfo").read() if container.exists("EncryptionInfo") else b""
        if any(int(n) > MAX_PASSWORD_ROUNDS for n in re.findall(rb'spinCount="(\d{1,20})"', described)):
            raise PdfExtractionError("This file's password protection is not one Excel makes, so it was refused.")
        opened = io.BytesIO()
        file = msoffcrypto.OfficeFile(io.BytesIO(data))
        file.load_key(password=password)
        file.decrypt(opened)
    except PdfExtractionError:
        raise
    except msoffcrypto.exceptions.InvalidKeyError as exc:
        raise PdfPasswordIncorrect("That password did not open the file. Check it and try again.") from exc
    except Exception as exc:  # a damaged container raises many types
        raise PdfExtractionError("This password-protected file could not be opened. Open it, remove the password, save it, then upload that.") from exc
    result = opened.getvalue()
    if _LOCKED_STREAM in result[:4096] or result == data:
        raise PdfExtractionError("This password-protected file could not be opened.")
    return result


def _read_xls(data: bytes, password: str | None = None) -> PdfDocument:
    """An Excel 97-2003 workbook. The format is not a zip, so there is no compressed size to check: the upload limit bounds it."""
    import xlrd

    try:
        book = xlrd.open_workbook(file_contents=data, on_demand=True, ragged_rows=True, logfile=io.StringIO())
    except Exception as exc:  # xlrd raises many types for a bad workbook
        if "encrypted" in str(exc).lower():
            return _read_xls(_unlock(data, password))
        raise PdfExtractionError("This Excel file could not be opened.") from exc

    def value(cell):
        if cell.ctype == xlrd.XL_CELL_DATE:
            return xlrd.xldate_as_datetime(cell.value, book.datemode)
        if cell.ctype == xlrd.XL_CELL_BOOLEAN:
            return bool(cell.value)
        if cell.ctype == xlrd.XL_CELL_ERROR:
            return None
        if cell.ctype == xlrd.XL_CELL_NUMBER and cell.value.is_integer():
            return int(cell.value)  # every number in this format is a float; as in .xlsx, a whole one reads as whole
        return cell.value

    pages: list[PdfPage] = []
    try:
        for index in range(min(book.nsheets, MAX_SHEETS)):
            sheet = book.sheet_by_index(index)
            rows: list[list[str]] = []
            for number in range(sheet.nrows):
                row = [_cell(value(cell)) for cell in sheet.row(number)[:MAX_COLUMNS]]
                while row and not row[-1]:
                    row.pop()
                rows.append(row)
            page = _page_of(len(pages) + 1, rows)
            if page.has_text:
                pages.append(page)
            book.unload_sheet(index)
    except Exception as exc:
        raise PdfExtractionError("This Excel file could not be opened.") from exc
    finally:
        book.release_resources()
    return _document("xls", pages)


class _Tables(HTMLParser):
    """The tables of a web page as rows of text, and the words outside them. Nothing in the page is run, fetched or shown."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self.loose: list[str] = []
        self._open: list[list[list[str]]] = []  # tables may be nested: the innermost takes the rows
        self._cell: list[str] | None = None
        self._span = 1
        self._hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._hidden += 1
        elif tag == "table":
            self._end_cell()
            self._open.append([])
        elif tag == "tr" and self._open:
            self._end_cell()
            self._open[-1].append([])
        elif tag in ("td", "th") and self._open:
            self._end_cell()
            if not self._open[-1]:
                self._open[-1].append([])
            self._cell = []
            span = dict(attrs).get("colspan") or "1"
            self._span = min(int(span), MAX_COLUMNS) if span.isdigit() and int(span) else 1
        elif tag in ("br", "p", "div") and self._cell is not None:
            self._cell.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._hidden = max(0, self._hidden - 1)
        elif tag in ("td", "th", "tr"):
            self._end_cell()
        elif tag == "table" and self._open:
            self._end_cell()
            self.tables.append(self._open.pop())

    def handle_data(self, data):
        if self._hidden:
            return
        if self._cell is not None:
            self._cell.append(data)
        elif data.strip():
            self.loose.append(" ".join(data.split()))

    def _end_cell(self):
        if self._cell is None or not self._open:
            return
        row = self._open[-1][-1]
        row.append(" ".join("".join(self._cell).split()))
        row.extend([""] * (self._span - 1))  # a cell across several columns keeps the ones after it in place
        del row[MAX_COLUMNS:]
        self._cell = None

    def finish(self):
        self.close()
        self._end_cell()
        while self._open:  # a page cut off, or one that never closes its table
            self.tables.append(self._open.pop())


def _read_html(data: bytes) -> PdfDocument:
    reader = _Tables()
    reader.feed(_text_of(data, "This file"))
    reader.finish()
    tables = [[row for row in table if any(row)] for table in reader.tables]
    if any(len(table) > MAX_ROWS for table in tables):
        raise PdfExtractionError(f"A table has more than {MAX_ROWS:,} rows. Send one statement at a time.")
    lines = reader.loose + ["  ".join(cell for cell in row if cell) for table in tables for row in table]
    page = PdfPage(page_number=1, text="\n".join(lines), tables=tuple(normalise_table(table) for table in tables if table))
    return _document("html", [page] if page.has_text else [])


_SS = "{urn:schemas-microsoft-com:office:spreadsheet}"


def _read_sheet_xml(data: bytes) -> PdfDocument:
    """Excel 2003's XML workbook."""
    from defusedxml import ElementTree

    try:
        root = ElementTree.fromstring(data.strip())
    except Exception as exc:
        raise PdfExtractionError("This Excel file could not be opened.") from exc
    pages: list[PdfPage] = []
    for sheet in list(root.iter(f"{_SS}Worksheet"))[:MAX_SHEETS]:
        rows: list[list[str]] = []
        for node in sheet.iter(f"{_SS}Row"):
            if len(rows) >= MAX_ROWS:
                raise PdfExtractionError(f"A sheet has more than {MAX_ROWS:,} rows. Send one statement at a time.")
            row: list[str] = []
            for cell in node.findall(f"{_SS}Cell"):
                at = cell.get(f"{_SS}Index", "")
                if at.isdigit() and len(row) < int(at) - 1 < MAX_COLUMNS:
                    row += [""] * (int(at) - 1 - len(row))  # empty cells are left out of the file, not written blank
                holder = cell.find(f"{_SS}Data")
                text = "" if holder is None else " ".join("".join(holder.itertext()).split())
                if holder is not None and holder.get(f"{_SS}Type") == "DateTime":
                    try:
                        text = _cell(datetime.datetime.fromisoformat(text))
                    except ValueError:
                        pass
                row.append(text)
            rows.append(row[:MAX_COLUMNS])
        page = _page_of(len(pages) + 1, rows)
        if page.has_text:
            pages.append(page)
    return _document("sheet_xml", pages)


def _text_of(data: bytes, what: str) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise PdfExtractionError(f"{what} could not be read as text.")


def _read_csv(data: bytes) -> PdfDocument:
    text = _text_of(data, "This CSV")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows: list[list[str]] = []
    for index, raw in enumerate(csv.reader(io.StringIO(text), dialect)):
        if index >= MAX_ROWS:
            raise PdfExtractionError(f"This CSV has more than {MAX_ROWS:,} rows. Send one statement at a time.")
        rows.append([" ".join(c.split()) for c in raw[:MAX_COLUMNS]])
    return _document("csv", [_page_of(1, rows)])


# ---------------------------------------------------------------------------
# Word
# ---------------------------------------------------------------------------

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _read_docx(data: bytes) -> PdfDocument:
    archive = _guard_zip(data)
    from defusedxml import ElementTree

    try:
        root = ElementTree.fromstring(archive.read("word/document.xml"))
    except Exception as exc:
        raise PdfExtractionError("This Word file could not be opened.") from exc
    body = root.find(f"{_W}body")
    if body is None:
        raise PdfExtractionError("This Word file has no content.")

    def paragraph(node) -> str:
        return " ".join("".join(t.text or "" for t in node.iter(f"{_W}t")).split())

    lines: list[str] = []
    tables = []
    for child in body:
        if child.tag == f"{_W}p":
            text = paragraph(child)
            if text:
                lines.append(text)
        elif child.tag == f"{_W}tbl":
            rows = []
            for tr in child.iter(f"{_W}tr"):
                row = [" ".join(paragraph(p) for p in tc.iter(f"{_W}p")).strip() for tc in tr.findall(f"{_W}tc")][:MAX_COLUMNS]
                rows.append(row)
                if any(row):
                    lines.append("  ".join(c for c in row if c))
            rows = [r for r in rows if any(r)]
            if rows:
                tables.append(normalise_table(rows))
            if len(rows) > MAX_ROWS:
                raise PdfExtractionError(f"A table has more than {MAX_ROWS:,} rows.")
    page = PdfPage(page_number=1, text="\n".join(lines), tables=tuple(tables))
    return _document("docx", [page] if page.has_text else [])


# ---------------------------------------------------------------------------
# Photos and scans
# ---------------------------------------------------------------------------


def _read_images(data: bytes) -> list[bytes]:
    from PIL import Image, ImageOps, UnidentifiedImageError

    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    try:
        image = Image.open(io.BytesIO(data))
        if image.format not in _IMAGE_FORMATS:
            raise UnsupportedFileError(describe_refusal(b"", ""))
        frames = getattr(image, "n_frames", 1)
        if frames > MAX_IMAGE_PAGES:
            raise PdfExtractionError(f"This image has {frames} pages; send up to {MAX_IMAGE_PAGES}.")
        pages: list[bytes] = []
        for index in range(frames):
            image.seek(index)
            frame = ImageOps.exif_transpose(image).convert("RGB")
            if max(frame.size) > MAX_IMAGE_SIDE:
                frame.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
            out = io.BytesIO()
            frame.save(out, format="PNG", optimize=True)
            pages.append(out.getvalue())
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as exc:
        raise PdfExtractionError("This image could not be opened, or is too large.") from exc
    return pages
