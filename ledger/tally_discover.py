"""Which ledgers and bank accounts a set of Tally files implies, and the group each most likely belongs in.

Pure: names in, proposals out. A person confirms or changes every proposal before anything is created, so a wrong guess costs a click, not
the books. Each proposal says why it was guessed, and says so plainly when the evidence was thin (``unsure``).

A ledger's group is decided from how the files use it, strongest evidence first: what its *name* says (a bank, a tax, a round-off), then
the part it plays in a voucher (the party of a sale is a debtor, the head of a purchase is a purchase account), and, from a bank report
alone, the direction of the money.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from classify.models import LedgerGroup as G
from ledger.models import VoucherType
from ledger.tally_bankreport import ParsedBankReport
from ledger.tally_parse import ParsedMasters, normal_name, resolve_group
from ledger.tally_vouchers import ParsedVoucher

_BANK_WORDS = re.compile(r"\b(bank|a/c|ac|sb|current|savings)\b")
_LOAN_WORDS = re.compile(r"\b(loan|cc|od|overdraft|cash credit|term loan)\b")
_CARD_WORDS = re.compile(r"\bcredit card\b")
_COMPANY_WORDS = re.compile(r"\b(ltd|limited|pvt|private|traders|trading|industries|agro|agency|agencies|enterprises|stores|corp|co|company|distributors|foods|oils)\b")
_TCS = re.compile(r"\btcs\b")
_ACCOUNT_NUMBER = re.compile(r"\d{6,}")
_GST_WORDS = ("cgst", "sgst", "igst", "utgst", "cess")
#: Words that say a ledger is what was bought, sold or spent on, whatever tax its name also carries ("Purchase IGST").
_HEAD_WORDS = re.compile(r"\b(purchases?|sales?|expenses?|transport(ation)?|freight|cartage|charges)\b")
#: Words that say it is the tax after all ("Input IGST on Purchase").
_TAX_WORDS = re.compile(r"\b(input|output|payable|receivable|credit|itc)\b")
#: The party of a sale or a purchase: the voucher itself says who the customer or the supplier is.
_SALE_PARTY, _PURCHASE_PARTY = "The customer on a sale", "The supplier on a purchase"


@dataclass
class Proposal:
    name: str
    group: str
    reason: str
    #: How many times the files use it.
    uses: int = 0
    #: The evidence was thin: a person should look at this one.
    unsure: bool = False


@dataclass
class AccountProposal:
    """A bank, loan or card account the files imply, to be added to the client."""

    ledger: str
    kind: str
    bank_code: str
    #: Read from the ledger's name when it carries one; blank when the person must type it.
    account_number: str


@dataclass
class Discovery:
    ledgers: list[Proposal] = field(default_factory=list)
    accounts: list[AccountProposal] = field(default_factory=list)


def name_group(name: str) -> tuple[str, str] | None:
    """The group a ledger's name alone settles, with the reason; None when the name says nothing."""
    key = normal_name(name)
    if key in ("cash", "cash-in-hand", "petty cash", "cash in hand"):
        return G.CASH, "Cash by name"
    if _CARD_WORDS.search(key):
        return G.CURRENT_LIABILITY, "A credit card by name"
    if _LOAN_WORDS.search(key) and (_ACCOUNT_NUMBER.search(key) or "loan" in key):
        return G.LOAN, "A loan or cash-credit account by name"
    if _BANK_WORDS.search(key) and _ACCOUNT_NUMBER.search(key):
        return G.BANK, "A bank account by name and number"
    if any(t in key for t in _GST_WORDS) and not _head_named_after_tax(key):
        return G.DUTIES_AND_TAXES, "GST by name"
    if _TCS.search(key):
        return G.CURRENT_ASSET, "Tax collected at source by name"
    if re.search(r"\btds\b", key):
        return G.DUTIES_AND_TAXES, "Tax deducted at source by name"
    if "round" in key or key in ("r/f", "r/off"):
        return G.INDIRECT_EXPENSE, "Round-off by name"
    if "suspense" in key:
        return G.SUSPENSE, "Suspense by name"
    return None


def _head_named_after_tax(key: str) -> bool:
    """Whether a name carries both a tax and what the tax is on, so the name alone cannot say which the ledger is."""
    return any(t in key for t in _GST_WORDS) and bool(_HEAD_WORDS.search(key)) and not _TAX_WORDS.search(key)


def _head_or_tax(line, lines) -> tuple[str, str]:
    """A ledger named "Purchase IGST" or "IGST on Purchase", told apart by the money: the tax is always the smaller part of its side."""
    key = normal_name(line.ledger)
    same_side = [abs(o.signed_paise) for o in lines if (o.signed_paise > 0) == (line.signed_paise > 0)]
    if abs(line.signed_paise) < max(same_side):
        return G.DUTIES_AND_TAXES, "GST by name, and the smaller part of its vouchers"
    if re.search(r"\bpurchases?\b", key):
        return G.PURCHASE, "A purchase head by name; the tax is on another ledger"
    if re.search(r"\bsales?\b", key):
        return G.SALES, "A sales head by name; the tax is on another ledger"
    return G.INDIRECT_EXPENSE, "An expense by name; the tax is on another ledger"


def _best(counts: Counter) -> tuple[tuple[str, str], bool]:
    """The group a ledger's votes come to, with the reason, and whether they really disagreed.

    Being the customer on one sale, or the supplier on one purchase, says who a party is; however many payments and receipts follow
    only say that money moved. So those votes settle it between them when there are any, and the rest are not counted.
    """
    parties = Counter({vote: n for vote, n in counts.items() if vote[1] in (_SALE_PARTY, _PURCHASE_PARTY)})
    deciding = parties or counts
    return deciding.most_common(1)[0][0], len({group for group, _reason in deciding}) > 1


def _account_for(name: str, group: str) -> AccountProposal | None:
    if group not in (G.BANK, G.LOAN, G.BANK_OD):
        return None
    number = max(_ACCOUNT_NUMBER.findall(name), key=len, default="")
    key = normal_name(name)
    # A person's unsecured loan sits in a loan group too, but is not an account at a bank: it needs a bank word or an account number.
    if group == G.LOAN and not number and not (_BANK_WORDS.search(key) or _LOAN_WORDS.search(key)):
        return None
    words = re.findall(r"[A-Za-z]+", name)
    code = (words[0] if words else "BANK").upper()[:16]
    return AccountProposal(ledger=name, kind="LOAN" if group in (G.LOAN, G.BANK_OD) else "BANK", bank_code=code, account_number=number)


#: Tally's own books-wide ledgers, which a masters export lists but no client of ours needs created.
_TALLY_OWN = {"profit & loss a/c"}


def master_groups(masters: ParsedMasters) -> dict[str, tuple[str, str, str | None]]:
    """Each ledger of a masters export: normalised name -> (name as written, the group Tally puts it in, that group or None when not ours).

    The group is read from the ledger's own parent in the file, walked up to the nearest group we know, so a firm's own sub-group
    (a "Fertilizer Dealers" group under Sundry Debtors) still lands on Sundry Debtors.
    """
    out: dict[str, tuple[str, str, str | None]] = {}
    for ledger in masters.ledgers:
        key = normal_name(ledger.name)
        if key in _TALLY_OWN:
            continue
        resolved = resolve_group(ledger.parent, masters.groups)
        out[key] = (ledger.name, ledger.parent, resolved.group)
    return out


def discover(
    vouchers: list[ParsedVoucher],
    reports: list[tuple[str, ParsedBankReport]],
    existing: set[str],
    masters: dict[str, tuple[str, str, str | None]] | None = None,
) -> Discovery:
    """Propose the ledgers (and bank accounts) the files use that the client does not have yet.

    ``reports`` pairs each bank report with the name of the bank ledger it is the report of. ``existing`` is the normalised names of the
    client's ledgers, which are left alone. ``masters`` (from ``master_groups``) is what Tally itself says each ledger's group is: it
    settles the group outright, so a ledger named in it is never a guess, and a ledger only the masters list is proposed too.
    """
    masters = masters or {}
    votes: dict[str, Counter] = defaultdict(Counter)
    spelled: dict[str, str] = {}
    uses: Counter = Counter()
    unsure_only: dict[str, bool] = {}

    def vote(name: str, group: str, reason: str, *, weak: bool = False) -> None:
        key = normal_name(name)
        spelled.setdefault(key, name)
        votes[key][(group, reason)] += 1
        unsure_only[key] = unsure_only.get(key, True) and weak

    for v in vouchers:
        for line in v.lines:
            key = normal_name(line.ledger)
            spelled.setdefault(key, line.ledger)
            uses[key] += 1
            settled = name_group(line.ledger)
            if settled:
                vote(line.ledger, *settled)
            elif _head_named_after_tax(key):
                vote(line.ledger, *_head_or_tax(line, v.lines))
            elif v.tally_type in (VoucherType.SALES, VoucherType.CREDIT_NOTE) or v.tally_type in ("Sales", "Credit Note"):
                vote(line.ledger, G.DEBTOR if line.is_party else G.SALES, _SALE_PARTY if line.is_party else "Booked as the sales head")
            elif v.tally_type in (VoucherType.PURCHASE, VoucherType.DEBIT_NOTE) or v.tally_type in ("Purchase", "Debit Note"):
                vote(line.ledger, G.CREDITOR if line.is_party else G.PURCHASE, _PURCHASE_PARTY if line.is_party else "Booked as the purchase head")
            elif v.tally_type == "Receipt":
                vote(line.ledger, G.DEBTOR if line.bills else (G.INDIRECT_INCOME if line.signed_paise < 0 else G.SUSPENSE), "Received from", weak=not line.bills)
            elif v.tally_type == "Payment":
                vote(line.ledger, G.CREDITOR if line.bills else (G.INDIRECT_EXPENSE if line.signed_paise > 0 else G.SUSPENSE), "Paid to", weak=not line.bills)
            else:
                vote(line.ledger, G.SUSPENSE, "Used in a journal or contra; no clear group", weak=True)

    for subject, report in reports:
        spelled.setdefault(normal_name(subject), subject)
        settled = name_group(subject) or (G.BANK, "The bank ledger this report is for")
        vote(subject, *settled)
        for row in report.rows:
            key = normal_name(row.counter)
            spelled.setdefault(key, row.counter)
            uses[key] += 1
            settled = name_group(row.counter)
            if settled:
                vote(row.counter, *settled)
                continue
            company = bool(_COMPANY_WORDS.search(key))
            paid = row.signed_paise < 0  # money out of the bank
            if company:
                vote(row.counter, G.CREDITOR if paid else G.DEBTOR, "Looks like a business; paid to" if paid else "Looks like a business; received from", weak=True)
            else:
                vote(row.counter, G.INDIRECT_EXPENSE if paid else G.INDIRECT_INCOME, "An expense paid from the bank" if paid else "Income received in the bank", weak=True)

    for key, (written, _parent, _group) in masters.items():
        spelled.setdefault(key, written)
        votes.setdefault(key, Counter())

    # A group of the firm's own that we cannot place ("WholeSale Party") is placed by what most of its members turned out to be: if the
    # vouchers show most of them as suppliers, the rest are suppliers too, though only a bank payment or a journal mentions them.
    group_votes: dict[str, Counter] = defaultdict(Counter)
    for key, (_written, parent, settled_group) in masters.items():
        if settled_group is None and parent and votes.get(key) and not unsure_only.get(key, False):
            group_votes[normal_name(parent)][_best(votes[key])[0][0]] += 1

    out = Discovery()
    for key, counts in sorted(votes.items(), key=lambda kv: spelled[kv[0]].lower()):
        if key in existing:
            continue
        if key in masters:
            written, parent, settled_group = masters[key]
            if settled_group is not None:
                group, reason, unsure = settled_group, f"Its group in Tally: {parent or 'none given'}", False
            else:  # the file puts it under a group of the firm's own that we cannot place
                own = _best(counts)[0] if counts else (G.SUSPENSE, "")
                siblings = group_votes.get(normal_name(parent))
                group, reason, unsure = own[0], f"Tally puts it under {parent!r}, which is not a standard group; check it", True
                if siblings:
                    sibling_group, agreeing = siblings.most_common(1)[0]
                    total = sum(siblings.values())
                    where = f"Tally puts it under {parent!r}; {agreeing} of {total} ledgers there are {G(sibling_group).label}"
                    if own[0] == sibling_group:
                        group, reason, unsure = sibling_group, where + ", and the vouchers agree", False
                    elif sibling_group in (G.CREDITOR, G.DEBTOR) and own[0] not in (G.CREDITOR, G.DEBTOR):
                        group, reason, unsure = sibling_group, where, agreeing / total < 0.8
            out.ledgers.append(Proposal(name=spelled[key], group=group, reason=reason, uses=uses.get(key, 0), unsure=unsure))
            account = _account_for(spelled[key], group)
            if account is not None:
                out.accounts.append(account)
            continue
        (group, reason), split = _best(counts)
        out.ledgers.append(
            Proposal(name=spelled[key], group=group, reason=reason, uses=uses.get(key, 0), unsure=unsure_only.get(key, False) or split)
        )
        account = _account_for(spelled[key], group)
        if account is not None:
            out.accounts.append(account)
    return out
