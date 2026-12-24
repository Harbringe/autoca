"""Documents, accounts, statements and the rows read out of them.

Note what is *not* here: the account number. It is encrypted at rest and there
is no reason an API response should decrypt it -- ``account_last4`` identifies
an account to a person perfectly well, and a list screen showing thirty accounts
should not cost thirty decryptions. The full number is available on the detail
endpoint, to a caller who asked for exactly that one account.
"""

from __future__ import annotations

from django.conf import settings
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from api.fields import MoneySerializerMixin, PaiseField
from banking import coverage
from banking.ingest import opening_to_confirm
from banking.models import BankAccount, Statement, StatementTransaction
from documents.models import Document
from integrations import files
from integrations.pdf.base import PdfExtractionError
from integrations.registry import get_pdf


class DocumentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Document
        fields = [
            "id",
            "kind",
            "original_filename",
            "sha256",
            "byte_size",
            "page_count",
            "pipeline_tier",
            "status",
            "failure_reason",
            "created_at",
        ]
        read_only_fields = fields


class StatementGapSerializer(MoneySerializerMixin, serializers.Serializer):
    """A period of one account with no statement on file, and the bank's balance on each side of it."""

    money = ("from_paise", "to_paise", "movement_paise")

    after = serializers.DateField(help_text="The last day on file before the gap.")
    before = serializers.DateField(help_text="The first day on file after it.")
    from_paise = PaiseField(help_text="The balance the account closed at on `after`.")
    to_paise = PaiseField(help_text="The balance it opened at on `before`.")
    movement_paise = PaiseField(help_text="What the missing transactions must add up to.")


class OpeningToConfirmSerializer(MoneySerializerMixin, serializers.Serializer):
    money = ("balance_paise",)

    as_of = serializers.DateField()
    balance_paise = PaiseField()


class BankAccountSerializer(MoneySerializerMixin, serializers.ModelSerializer):
    money = ("opening_balance_paise",)

    label = serializers.CharField(source="__str__", read_only=True)
    has_opening_balance = serializers.BooleanField(read_only=True)
    missing_periods = serializers.SerializerMethodField(help_text="Periods between this account's statements that no statement covers.")
    opening_to_confirm = serializers.SerializerMethodField(
        help_text=(
            "The opening balance the statements on file call for, when it is not the one confirmed: none is confirmed yet, or statements "
            "from before it have arrived and run up to it. Rows dated before the confirmed opening cannot be posted until it is moved."
        )
    )

    def _coverage(self, account) -> coverage.Coverage:
        """Worked out once for the whole list, not once an account."""
        known = self.context.setdefault("_coverage", {})
        if account.pk not in known:
            listed = getattr(self.parent, "instance", None) if self.parent is not None else None
            accounts = list(listed) if isinstance(listed, list | tuple) else [account]
            known.update(coverage.coverage_of(accounts if account in accounts else [account]))
        return known[account.pk]

    @extend_schema_field(StatementGapSerializer(many=True))
    def get_missing_periods(self, account):
        return StatementGapSerializer(self._coverage(account).gaps, many=True).data

    @extend_schema_field(OpeningToConfirmSerializer(allow_null=True))
    def get_opening_to_confirm(self, account):
        found = opening_to_confirm(account, self._coverage(account))
        return OpeningToConfirmSerializer(found).data if found else None

    class Meta:
        model = BankAccount
        fields = [
            "id",
            "label",
            "client",
            "bank_code",
            "kind",
            "account_last4",
            "ifsc",
            "ledger_name",
            "opening_balance_paise",
            "opening_as_of",
            "has_opening_balance",
            "opening_basis",
            "missing_periods",
            "opening_to_confirm",
            "is_active",
            "created_at",
        ]
        read_only_fields = [f for f in fields if f != "ledger_name"]


class BankAccountDetailSerializer(BankAccountSerializer):
    """As above, plus the decrypted identifiers. One account at a time."""

    account_number = serializers.CharField(read_only=True)
    account_holder = serializers.CharField(read_only=True)

    class Meta(BankAccountSerializer.Meta):
        fields = [*BankAccountSerializer.Meta.fields, "account_number", "account_holder"]


class MergeAccountSerializer(serializers.Serializer):
    into = serializers.UUIDField(help_text="The account to merge this one into: another of the same client's accounts, of the same kind.")


class OpeningBalanceSerializer(serializers.Serializer):
    """Confirming what the client's books actually started from.

    Deliberately an explicit act rather than something inferred. A client
    onboarding in October has six months of history this system never saw, and
    starting them at the October statement's opening line misstates every
    balance from then on.
    """

    opening_balance_paise = PaiseField()
    opening_as_of = serializers.DateField(
        help_text="The date that balance was true. Normally the first day of the period."
    )
    acknowledge_difference = serializers.BooleanField(
        default=False,
        help_text=(
            "Set to keep a figure that differs from the opening of the statement beginning on that date. "
            "Without it a difference (and above all a flipped sign on an overdraft) is refused with `409 opening_differs`."
        ),
    )


class OpeningCheckSerializer(serializers.Serializer):
    """A statement's opening beside what the books held at the close of the day before."""

    status = serializers.ChoiceField(choices=["MATCHES", "DIFFERS", "CALCULATED", "WAITING", "UNKNOWN"])
    message = serializers.CharField()
    closing_on = serializers.DateField()
    books_paise = serializers.IntegerField(allow_null=True)
    books_display = serializers.CharField(allow_null=True)
    statement_paise = serializers.IntegerField()
    statement_display = serializers.CharField()
    worked_back_paise = serializers.IntegerField(allow_null=True)
    worked_back_display = serializers.CharField(allow_null=True)
    worked_back_as_of = serializers.DateField(allow_null=True)


class OpeningSuggestionSerializer(serializers.Serializer):
    opening_balance_paise = serializers.IntegerField(allow_null=True)
    opening_balance_display = serializers.CharField(allow_null=True)
    opening_as_of = serializers.DateField(allow_null=True)
    basis = serializers.CharField(allow_blank=True, help_text="STATEMENT, TALLY, or blank when a person confirmed the opening.")
    check = OpeningCheckSerializer(allow_null=True)


class StatementSerializer(MoneySerializerMixin, serializers.ModelSerializer):
    money = (
        "opening_balance_paise",
        "closing_balance_paise",
        "total_debit_paise",
        "total_credit_paise",
    )

    document = DocumentSerializer(read_only=True)
    bank_account_label = serializers.CharField(source="bank_account.__str__", read_only=True)
    rows_held = serializers.SerializerMethodField(
        help_text=(
            "How many of its rows are kept with this statement. Fewer than `transaction_count` when it shares days with a statement "
            "uploaded before it: those rows are on file once, with that one. Add these up, not `transaction_count`, for a total."
        )
    )

    def get_rows_held(self, statement) -> int:
        held = getattr(statement, "held", None)
        return statement.transactions.count() if held is None else held

    class Meta:
        model = Statement
        fields = [
            "id",
            "bank_account",
            "bank_account_label",
            "document",
            "period_start",
            "period_end",
            "opening_balance_paise",
            "closing_balance_paise",
            "total_debit_paise",
            "total_credit_paise",
            "transaction_count",
            "rows_held",
            "parser",
            "parser_version",
            "created_at",
        ]
        read_only_fields = fields


class StatementTransactionSerializer(MoneySerializerMixin, serializers.ModelSerializer):
    money = ("debit_paise", "credit_paise", "balance_paise", "amount_paise")

    is_debit = serializers.BooleanField(read_only=True)
    amount_paise = PaiseField(read_only=True)

    class Meta:
        model = StatementTransaction
        fields = [
            "id",
            "statement",
            "bank_account",
            "row_number",
            "value_date",
            "narration",
            "cheque_number",
            "branch_code",
            "debit_paise",
            "credit_paise",
            "balance_paise",
            "amount_paise",
            "is_debit",
        ]
        read_only_fields = fields


class StatementUploadSerializer(serializers.Serializer):
    """A statement PDF, for a client.

    The bank is not asked for and cannot be supplied. It is read from the file:
    a dropdown is one more way to file a statement against the wrong account,
    and the statement itself is the authority on which account it belongs to.
    """

    password = serializers.CharField(
        required=False,
        allow_blank=True,
        write_only=True,
        trim_whitespace=False,
        max_length=128,
        style={"input_type": "password"},
        help_text="Only for a password-protected PDF, Excel or Word file. It opens the file for this one request: it is not stored, logged or kept, and the file is saved as it came, still locked.",
    )
    file = serializers.FileField(help_text="The statement as uploaded by the client: a PDF, an Excel sheet (.xlsx or .xls), a CSV, a Word file (.docx) or a photo or scan (JPG, PNG, WEBP, TIFF). The kind is read from the file, not its name.")

    def validate_file(self, upload):
        """A PDF, of a plausible size, before a byte of it is parsed.

        The size check is what stops a single request from holding the process's
        memory; the signature check is what stops a renamed executable or an
        HTML error page from reaching the PDF library at all. Neither trusts the
        filename or the declared content type, because both are supplied by the
        caller.
        """
        limit = settings.MAX_STATEMENT_UPLOAD_BYTES
        if upload.size > limit:
            raise serializers.ValidationError(
                f"This file is {upload.size / (1024 * 1024):.1f} MB; the limit is "
                f"{limit // (1024 * 1024)} MB. A bank statement should be well under that."
            )
        if upload.size == 0:
            raise serializers.ValidationError("The file is empty.")
        kind = files.sniff(upload.read(), upload.name)
        upload.seek(0)
        if kind is None:
            upload.seek(0)
            raise serializers.ValidationError(files.describe_refusal(upload.read(), upload.name))
        if kind != files.PDF:
            return upload
        # Extraction is the expensive step and its cost grows with the page count, so
        # the count is read first, cheaply. An unreadable file is left for ingest to
        # report in its own words.
        ceiling = settings.MAX_STATEMENT_PAGES
        try:
            given = (self.initial_data.get("password") or None) if hasattr(self, "initial_data") else None
            adapter = get_pdf()
            data = upload.read()
            pages = adapter.page_count(data, given) if given else adapter.page_count(data)
        except PdfExtractionError:
            pages = 0
        finally:
            upload.seek(0)
        if pages > ceiling:
            raise serializers.ValidationError(
                f"This PDF has {pages} pages; the limit is {ceiling}. A bank statement is "
                f"a few pages a month, so this is probably not one statement. Split it, or "
                f"upload one statement at a time."
            )
        return upload

    layout = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        help_text=(
            "Only after a statement was refused for its columns: a JSON object naming which table column holds what, "
            "counting from 0, like `{\"date\": 0, \"narration\": 4, \"debit\": 5, \"credit\": 6, \"balance\": 7}`. "
            "The reader still proves it against the statement's own running balance."
        ),
    )

    def validate_layout(self, value):
        if not value.strip():
            return None
        import json

        from banking.parsers.generic import GenericStatementParser

        try:
            chosen = json.loads(value)
        except ValueError as exc:
            raise serializers.ValidationError("The layout is not valid JSON.") from exc
        roles = GenericStatementParser.LAYOUT_ROLES
        if not isinstance(chosen, dict) or not chosen:
            raise serializers.ValidationError("Send an object like {\"date\": 0, \"balance\": 7, ...}.")
        for role, index in chosen.items():
            if role not in roles:
                raise serializers.ValidationError(f"{role!r} is not a column role. Use: {', '.join(roles)}.")
            if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < 60:
                raise serializers.ValidationError(f"The column for {role!r} must be a whole number from 0 to 59.")
        return chosen

    allow_gap = serializers.BooleanField(
        default=False,
        help_text=(
            "No longer needed and ignored: a statement that leaves a gap is loaded, and the missing period is shown on the "
            "account (`missing_periods`) until a statement that covers it is uploaded."
        ),
    )


class LayoutPreviewSerializer(serializers.Serializer):
    header = serializers.ListField(child=serializers.CharField(allow_blank=True), help_text="The table's own header cells, if it has one.")
    rows = serializers.ListField(child=serializers.ListField(child=serializers.CharField(allow_blank=True)), help_text="The first rows, cells shortened.")
    width = serializers.IntegerField(help_text="Number of columns.")
    total_rows = serializers.IntegerField(help_text="Transaction-shaped rows found in all.")
    proposed = serializers.DictField(child=serializers.IntegerField(), help_text="Role to column index, when the reader proved a layout.")
    error = serializers.CharField(allow_blank=True, help_text="Why the reader stopped, in words; blank when it read the table.")
