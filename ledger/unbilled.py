"""Sales, purchases and notes that are in the books without a bill: mostly cash sales, which owe nobody anything."""

from __future__ import annotations

from banking.models import BankAccount
from ledger.models import BillKind, Direction, JournalEntry, JournalLine, VoucherType
from ledger.tally_parse import normal_name

#: voucher type -> (kind of bill it would have been, the side the customer, the supplier or the money is on)
_KINDS = {
    VoucherType.SALES: (BillKind.SALES, Direction.DEBIT),
    VoucherType.CREDIT_NOTE: (BillKind.CREDIT_NOTE, Direction.CREDIT),
    VoucherType.PURCHASE: (BillKind.PURCHASE, Direction.CREDIT),
    VoucherType.DEBIT_NOTE: (BillKind.DEBIT_NOTE, Direction.DEBIT),
}


def unbilled_vouchers(client, financial_year: int | None = None) -> list[dict]:
    """One row per standing voucher, newest first, in three queries however many there are."""
    entries = JournalEntry.objects.filter(
        firm_id=client.firm_id, client=client, voucher_type__in=list(_KINDS), bill__isnull=True, supersedes__isnull=True, superseded_by_set__isnull=True
    )
    if financial_year is not None:
        entries = entries.filter(financial_year=financial_year)
    entries = list(
        entries.order_by("-entry_date", "-entry_no").values(
            "pk", "voucher_type", "type_name", "entry_no", "entry_date", "tally_voucher__tally_number"
        )
    )
    if not entries:
        return []
    banks = {normal_name(n) for n in BankAccount.objects.filter(firm_id=client.firm_id, client=client).values_list("ledger_name", flat=True)}
    #: entry -> [the money side's total, the largest line on it: its amount, name, and whether it is cash or a bank]
    money: dict = {}
    side = {e["pk"]: _KINDS[e["voucher_type"]][1] for e in entries}
    lines = JournalLine.objects.filter(firm_id=client.firm_id, entry_id__in=list(side)).select_related("ledger_account")
    for line in lines.iterator(chunk_size=2000):
        if line.direction != side[line.entry_id]:
            continue
        total = money.setdefault(line.entry_id, [0, 0, "", False])
        total[0] += line.amount_paise
        if line.amount_paise > total[1]:
            ledger = line.ledger_account
            total[1:] = [line.amount_paise, ledger.name, ledger.is_bank_or_cash or normal_name(ledger.name) in banks]
    rows = []
    for e in entries:
        amount, _largest, account, paid = money.get(e["pk"], (0, 0, "", False))
        rows.append(
            {
                "entry": e["pk"],
                "kind": _KINDS[e["voucher_type"]][0],
                "date": e["entry_date"],
                "voucher_type": e["type_name"] or e["voucher_type"],
                "entry_no": e["entry_no"],
                "reference": e["tally_voucher__tally_number"] or "",
                "account": account,
                "paid": paid,
                "amount_paise": amount,
            }
        )
    return rows
