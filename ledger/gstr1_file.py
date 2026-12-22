"""The GSTR-1 working in the shape of the GST portal's offline-tool JSON, for a person to check and upload.

Built from ``ledger.gstr1.build``, so it is exactly the figures on the working. What the books cannot say is left empty and listed under
``missing``: a place of supply nothing records, the taxpayer's aggregate turnover (``gt``, ``cur_gt``), and the split of nil-rated,
exempt and non-GST supplies by who they were made to. The portal's offline tool validates the file; run it through that before filing.
"""

from __future__ import annotations

import datetime

from ledger import gst_supply_types as supply
from ledger import gstr1
from ledger.models import SupplyType

RATE_KEYS = ("igst", "cgst", "sgst", "cess")


def _rs(paise: int) -> float:
    return round(abs(paise) / 100, 2)


def _signed(paise: int) -> float:
    """For the netted tables (7 and 12), where credit notes can exceed the sales."""
    return round(paise / 100, 2)


def _dmy(iso: str) -> str:
    return datetime.date.fromisoformat(iso).strftime("%d-%m-%Y")


def _items(row: dict) -> list[dict]:
    """An invoice's item entries: one for each rate on it."""
    return [
        {
            "num": num,
            "itm_det": {
                "rt": float(part["rate"]), "txval": _rs(part["taxable_paise"]), "iamt": _rs(part["igst_paise"]), "camt": _rs(part["cgst_paise"]),
                "samt": _rs(part["sgst_paise"]), "csamt": _rs(part["cess_paise"]),
            },
        }
        for num, part in enumerate(row["parts"], 1)
    ]


def _type(row: dict) -> dict:
    return {"rchrg": "Y" if row["reverse"] else "N", "inv_typ": supply.INVOICE_TYPE.get(row["supply_type"], "R")}


def _invoice(row: dict) -> dict:
    return {"inum": row["number"], "idt": _dmy(row["date"]), "val": _rs(row["value_paise"]), "pos": row["pos"], **_type(row), "itms": _items(row)}


def _note(row: dict) -> dict:
    return {"ntty": row["note"], "nt_num": row["number"], "nt_dt": _dmy(row["date"]), "val": _rs(row["value_paise"]), "pos": row["pos"], "itms": _items(row)}


def _unregistered_note(row: dict) -> dict:
    typ = {SupplyType.EXPORT_PAID: "EXPWP", SupplyType.EXPORT_UNPAID: "EXPWOP"}.get(row["supply_type"], "B2CL")
    out = {**_note(row), "typ": typ}
    if typ != "B2CL":
        out.pop("pos")  # an export has no state
    return out


def _export(row: dict) -> dict:
    out = {"inum": row["number"], "idt": _dmy(row["date"]), "val": _rs(row["value_paise"])}
    if row["shipping_bill_no"] and row["shipping_bill_date"]:
        out |= {"sbpcode": row["port_code"], "sbnum": row["shipping_bill_no"], "sbdt": _dmy(row["shipping_bill_date"])}
    return {**out, "itms": [{"txval": _rs(p["taxable_paise"]), "rt": float(p["rate"]), "iamt": _rs(p["igst_paise"]), "csamt": _rs(p["cess_paise"])} for p in row["parts"]]}


def _by(rows: list[dict], key: str, named: str, inner: str, make) -> list[dict]:
    out: dict[str, list] = {}
    for row in rows:
        out.setdefault(row[key], []).append(make(row))
    return [{named: which, inner: docs} for which, docs in out.items()]


def _inter(row: dict) -> str:
    return "INTER" if row["igst_paise"] else "INTRA"


def _operator_sales(rows: list[dict]) -> dict:
    """Table 15: sales the client pays the tax on as the operator, by whether the supplier and the buyer are registered."""
    listed: dict[tuple[str, str], list] = {}
    totals: dict[tuple, dict] = {}
    for r in rows:
        seller = r["ecommerce_gstin"]
        if r["gstin"]:
            invoice = {k: v for k, v in _invoice(r).items() if k != "rchrg"}
            listed.setdefault((seller, r["gstin"]), []).append({**invoice, "sply_ty": _inter(r), "flag": "N"})
            continue
        for p in r["parts"]:
            row = totals.setdefault((seller, r["pos"], p["rate"], _inter(r)), dict.fromkeys(("taxable", *RATE_KEYS), 0))
            for key in row:
                row[key] += p[f"{key}_paise"]
    out: dict[str, list] = {"b2b": [], "b2c": [], "urp2b": [], "urp2c": []}
    for (seller, buyer), invoices in listed.items():
        out["b2b" if seller else "urp2b"].append({**({"stin": seller} if seller else {}), "rtin": buyer, "inv": invoices})
    for (seller, pos, rate, where), t in totals.items():
        out["b2c" if seller else "urp2c"].append(
            {
                **({"stin": seller} if seller else {}), "pos": pos, "rt": float(rate), "sply_ty": where, "txval": _signed(t["taxable"]), "iamt": _signed(t["igst"]),
                "camt": _signed(t["cgst"]), "samt": _signed(t["sgst"]), "csamt": _signed(t["cess"]), "flag": "N",
            }
        )
    return {name: found for name, found in out.items() if found}


def _through(rows: list[dict]) -> list[dict]:
    return [
        {
            "etin": r["gstin"], "suppval": _signed(r["taxable_paise"]), "igst": _signed(r["igst_paise"]), "cgst": _signed(r["cgst_paise"]),
            "sgst": _signed(r["sgst_paise"]), "cess": _signed(r["cess_paise"]), "flag": "N",
        }
        for r in rows
    ]


def _nil(rows: list[dict]) -> dict:
    if not rows:
        return {}
    return {
        "inv": [
            {
                "sply_ty": f"{'INTR' if r['inter'] else 'INTRA'}{'B2B' if r['registered'] else 'B2C'}", "nil_amt": _signed(r["nil_paise"]),
                "expt_amt": _signed(r["exempt_paise"]), "ngsup_amt": _signed(r["non_gst_paise"]),
            }
            for r in rows
        ]
    }


def build(client, month: str, registration_id: str | None = None, work: dict | None = None) -> dict:
    work = work or gstr1.build(client, month, registration_id)
    year, mon = (int(p) for p in month.split("-"))
    seller = work["registration"]["gstin"] if work["registration"] else ""
    missing: list[str] = []
    if work["unassigned"]:
        missing.append(f"{work['unassigned']} sale(s) name none of the client's GSTINs, so they are in no return.")
    if not seller:
        missing.append("The client's GSTIN: no active GST registration is recorded.")
    missing.append("Aggregate turnover (gt) and the current year's turnover (cur_gt): the books cannot say what the taxpayer's was.")

    missing.extend(work["supply_type_problems"])
    b2cl: list[dict] = []
    if work["needs_place_of_supply"]:
        missing.append(f"The place of supply of {len(work['needs_place_of_supply'])} inter-state sale(s): set it on the working.")
    missing.extend(work["place_of_supply_conflicts"])
    for r in work["b2cl"]["rows"]:
        b2cl.append({"pos": r["pos"], "inv": [{"inum": r["number"], "idt": _dmy(r["date"]), "val": _rs(r["value_paise"]), "itms": _items(r)}]})

    b2cs: list[dict] = []
    for r in work["b2cs"]["rows"]:
        inter = r["supply"] == "Inter-state"
        if inter and not r["pos"]:
            missing.append(f"The place of supply of some inter-state B2C sales at {r['rate']}%.")
        b2cs.append(
            {
                "sply_ty": "INTER" if inter else "INTRA", "rt": float(r["rate"]), "typ": "OE", "pos": r["pos"],
                "txval": _signed(r["taxable_paise"]), "iamt": _signed(r["igst_paise"]), "camt": _signed(r["cgst_paise"]), "samt": _signed(r["sgst_paise"]), "csamt": _signed(r["cess_paise"]),
            }
        )

    exports = [{**r, "exp_typ": "WPAY" if r["supply_type"] == SupplyType.EXPORT_PAID else "WOPAY"} for r in work["exports"]["rows"]]
    if waiting := sum(1 for r in exports if not r["shipping_bill_no"]):
        missing.append(f"The shipping bill of {waiting} export(s). Services have none; for goods it can be added by an amendment later.")

    def hsn_rows(rows: list[dict]) -> list[dict]:
        return [
        {
            "num": i, "rt": float(h["rate"]), "hsn_sc": h["hsn"] if h["hsn"] != "—" else "", "desc": "", "uqc": h["unit"], "qty": h["quantity"],
            "val": _signed(h["taxable_paise"] + h["igst_paise"] + h["cgst_paise"] + h["sgst_paise"] + h["cess_paise"]), "txval": _signed(h["taxable_paise"]),
            "iamt": _signed(h["igst_paise"]), "camt": _signed(h["cgst_paise"]), "samt": _signed(h["sgst_paise"]), "csamt": _signed(h["cess_paise"]),
        }
        for i, h in enumerate(rows, 1)
        ]

    hsn = {key: rows for key in ("hsn_b2b", "hsn_b2c") if (rows := hsn_rows(work[key]))}
    if work["hsn_bills_without_items"]:
        missing.append(f"{work['hsn_bills_without_items']} invoice(s) have no item lines, so the HSN table leaves them out.")
    if any(not h["hsn_sc"] for rows in hsn.values() for h in rows):
        missing.append("An HSN code on every HSN line.")

    issued: dict[int, list] = {}
    for d in work["documents"]:
        rows = issued.setdefault({"": 1, "D": 4, "C": 5}[d["note"]], [])
        rows.append({"num": len(rows) + 1, "from": d["from"], "to": d["to"], "totnum": d["count"], "cancel": 0, "net_issue": d["count"]})
    docs = [{"doc_num": number, "docs": rows} for number, rows in issued.items()]

    ex = work["exempt_nil_non_gst"]
    if ex["untaxed_sales_paise"]:
        missing.append("What kind of supply the sales without GST are (export, SEZ, nil-rated, exempt or non-GST): say it on the working.")
    if ex["zero_rated_paise"] or ex["exempt_paise"] or ex["non_gst_paise"]:
        missing.append("Who the sales typed on the GSTR-3B working went to: only totals are held there, so they are not in tables 6A and 8.")
    operators = {"clttx": _through(work["through_operators"]["tcs"]), "paytx": _through(work["through_operators"]["operator_pays"])}

    payload = {
        "gstin": seller, "fp": f"{mon:02d}{year}", "gt": 0, "cur_gt": 0, "version": "GST3.1.6", "hash": "hash",
        "b2b": _by(work["b2b"]["rows"], "gstin", "ctin", "inv", _invoice), "b2cl": b2cl, "b2cs": b2cs,
        "cdnr": _by(work["credit_notes_registered"]["rows"], "gstin", "ctin", "nt", lambda r: {**_note(r), **_type(r)}),
        "cdnur": [_unregistered_note(r) for r in work["credit_notes_unregistered"]["rows"]],
        "exp": _by(exports, "exp_typ", "exp_typ", "inv", _export), "nil": _nil(work["nil_table"]),
        "supeco": {name: rows for name, rows in operators.items() if rows}, "ecom": _operator_sales(work["as_operator"]["rows"]),
        "hsn": hsn, "doc_issue": {"doc_det": docs},
    }
    return {"json": {k: v for k, v in payload.items() if v not in ([], {}, {"doc_det": []})}, "missing": list(dict.fromkeys(missing))}
