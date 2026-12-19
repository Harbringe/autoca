"""Making two records of one thing into one: a party, a product, or a ledger that was opened twice under two spellings.

Everything the duplicate had goes to the one that is kept: its entries, bills, bill lines, rules, cheques, budgets and opening balance.
Its name is remembered as another name of the kept one, so the next bill finds it. Nothing that was posted changes in date or amount.

Two kinds of evidence. **Sure** (the same GSTIN, a name that differs only in capitals, dots and spaces, a spelling a person confirmed, the
same product name and size) is made one by the system, when a bill is booked. **Alike** (names that only sound the same) is shown to a
person, who decides: two shops of one name can be two customers.

Never done, by anyone, from here: two parties with two different GSTINs, two ledgers in two different groups, two ledgers the client's own
Tally keeps apart, or anything with an entry inside signed-off books (the database refuses that as well). Every entry touched is written
to the change log as it was and as it is, and every record made one is in the audit trail.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field

from django.conf import settings
from django.db import DatabaseError, transaction

from classify.models import LedgerAccount, LedgerStatus, Party, PartyAlias, PartyRole
from core.identity import invoice_key, supplier_identity
from ledger import editing
from ledger.audit import ITEM_FIELDS, LEDGER_FIELDS, PARTY_FIELDS, record_master_change
from ledger.audit import snapshot as master_snapshot
from ledger.item_memory import similar
from ledger.item_names import tidy
from ledger.models import (
    Bill,
    BillKind,
    ChangeAction,
    JournalEntry,
    JournalLine,
    LedgerOpening,
    MasterChange,
    StockItem,
)
from ledger.name_check import sounds_of
from ledger.tally_parse import normal_name

logger = logging.getLogger(__name__)

PARTY, ITEM, LEDGER = "party", "item", "ledger"
#: Lists longer than this are not compared name by name for what only sounds alike.
ALIKE_LIMIT = 3000
#: How a ledger opened for one product is named (``item_ledgers.ledger_for``).
_SYSTEM_NAME = re.compile(r"(Purchases|Sales) - ")


class ConsolidateError(ValueError):
    """These two cannot be made one; the message says why."""


@dataclass
class Duplicate:
    kind: str
    keep: object
    others: list = field(default_factory=list)
    #: True when it is certain enough for the system to do by itself.
    sure: bool = False
    why: str = ""


# ---------------------------------------------------------------------------
# Finding them
# ---------------------------------------------------------------------------


def plain(name: str) -> str:
    """A name's letters and digits only, so capitals, dots and spaces do not make two of one.

    Marks are kept: the vowel signs of an Indian script are marks, and without them विमल and विमला are one name.
    """
    return "".join(c for c in unicodedata.normalize("NFC", str(name or "").casefold()) if unicodedata.category(c)[0] in "LMN")


def _groups(records, key) -> list[list]:
    by_key = defaultdict(list)
    for record in records:
        if (said := key(record)):
            by_key[said].append(record)
    return [g for g in by_key.values() if len(g) > 1]


def _used(model, column: str, client) -> dict:
    from django.db.models import Count

    rows = model.objects.filter(firm_id=client.firm_id, **({"client": client} if model is Bill else {"entry__client": client}))
    return dict(rows.exclude(**{f"{column}__isnull": True}).order_by().values_list(column).annotate(n=Count("pk")))


def _clash(a: Party, b: Party) -> bool:
    return bool(a.gstin_hash and b.gstin_hash and a.gstin_hash != b.gstin_hash)


def duplicate_parties(client, *, alike: bool = True) -> list[Duplicate]:
    parties = list(Party.objects.filter(firm_id=client.firm_id, client=client, is_active=True).select_related("ledger"))
    used = _used(JournalLine, "party_id", client)

    def best(group):
        return max(group, key=lambda p: (bool(p.ledger and p.ledger.tally_name), bool(p.gstin_hash), used.get(p.pk, 0), -p.created_at.timestamp()))

    out, taken = [], set()

    def add(group, sure, why):
        group = [p for p in group if p.pk not in taken]
        if len(group) < 2:
            return
        keep = best(group)
        others = [p for p in group if p is not keep and not _clash(p, keep)]
        # Two others with two GSTINs cannot both be the one kept: which of them it is, is a person's to say.
        if not others or len({p.gstin_hash for p in (keep, *others) if p.gstin_hash}) > 1:
            return
        taken.update(p.pk for p in (keep, *others))
        out.append(Duplicate(PARTY, keep, others, sure, why))

    for group in _groups(parties, lambda p: p.gstin_hash):
        add(group, True, "They have the same GSTIN.")
    for group in _groups(parties, lambda p: plain(p.canonical_name)):
        add(group, True, "The name is the same but for capitals, dots or spaces.")
    by_id = {p.pk: p for p in parties}
    known = {plain(a.alias_display): by_id.get(a.party_id) for a in PartyAlias.objects.filter(firm_id=client.firm_id, client=client)}
    for party in parties:
        owner = known.get(plain(party.canonical_name))
        if owner is not None and owner.pk != party.pk:
            add([owner, party], True, "This name was confirmed before as another spelling of the same party.")
    if alike and len(parties) <= ALIKE_LIMIT:
        for group in _groups(parties, _sound_key):
            add(group, False, "The names sound the same.")
    return out


def _sound_key(party) -> tuple[str, ...]:
    said = sounds_of(party.canonical_name)
    return said if len(said) >= 2 and sum(map(len, said)) >= 5 else ()


def duplicate_items(client, *, alike: bool = True) -> list[Duplicate]:
    items = list(StockItem.objects.filter(firm_id=client.firm_id, client=client).select_related("purchase_ledger", "sales_ledger").order_by("created_at"))

    def best(group):
        return max(group, key=lambda i: (any(x and x.tally_name for x in (i.purchase_ledger, i.sales_ledger)), bool(i.hsn_sac), -i.created_at.timestamp()))

    def agree(group) -> bool:
        """One way of counting and one HSN, or a quantity of boxes would be added to one of pieces."""
        return all(len({v.casefold() for i in group if (v := getattr(i, f))}) < 2 for f in ("unit", "hsn_sac"))

    out, taken = [], set()
    for group in _groups(items, lambda i: plain(tidy(i.name).name)):
        keep, sure = best(group), agree(group)
        taken.update(i.pk for i in group)
        why = "The product and its size are the same." + ("" if sure else " They are counted in different units or have different HSN codes, so check first.")
        out.append(Duplicate(ITEM, keep, [i for i in group if i is not keep], sure, why))
    left = [i for i in items if i.pk not in taken]
    if alike and len(left) <= ALIKE_LIMIT // 10:
        while left:
            first = left.pop(0)
            group = [first, *[i for i in left if similar(first.name, i.name)]]
            if len(group) > 1:
                left = [i for i in left if i not in group]
                keep = best(group)
                out.append(Duplicate(ITEM, keep, [i for i in group if i is not keep], False, "The names share most of their words."))
    return out


def duplicate_ledgers(client) -> list[Duplicate]:
    """Two ledgers of one group whose names differ only in capitals, dots or spaces. A party's own account goes with its party."""
    ledgers = list(
        LedgerAccount.objects.filter(
            firm_id=client.firm_id, client=client, status=LedgerStatus.ACTIVE, is_active=True, party_record__isnull=True, employee_record__isnull=True
        )
    )
    ledgers = [x for x in ledgers if not x.is_bank_or_cash]
    used = _used(JournalLine, "ledger_account_id", client)
    out = []
    for group in _groups(ledgers, lambda x: (x.group, plain(x.name)) if plain(x.name) else None):
        tally = {x.pk: _in_tally(x) for x in group}
        keep = max(group, key=lambda x: (tally[x.pk], used.get(x.pk, 0), -x.created_at.timestamp()))
        others = [x for x in group if x is not keep and not tally[x.pk]]
        if others:
            out.append(Duplicate(LEDGER, keep, others, True, "The name is the same but for capitals, dots or spaces."))
    return out


def find(client, *, alike: bool = True) -> list[Duplicate]:
    return [*duplicate_parties(client, alike=alike), *duplicate_items(client, alike=alike), *duplicate_ledgers(client)]


# ---------------------------------------------------------------------------
# Making them one
# ---------------------------------------------------------------------------


def _same_client(source, keep) -> None:
    if source.pk == keep.pk or source.client_id != keep.client_id or source.firm_id != keep.firm_id:
        raise ConsolidateError("Choose two different records of this client.")


def _move(source, keep, *, done: frozenset[str]) -> None:
    """Point everything that refers to ``source`` at ``keep``. ``done`` names the models handled by hand."""
    # Hidden ones too (a related name of "+"), such as a product's purchase ledger: left alone they would be blanked by the delete.
    relations = (f for f in source._meta.get_fields(include_hidden=True) if f.auto_created and not f.concrete and f.one_to_many)
    for relation in relations:
        if relation.related_model.__name__ in done:
            continue
        relation.related_model.objects.filter(**{relation.field.name: source}).update(**{relation.field.name: keep})


def _entries(client, **lines) -> list[JournalEntry]:
    """The entries with such a line, locked for the change, refused if any is inside signed-off books."""
    wanted = JournalLine.objects.filter(entry__client_id=client.pk, firm_id=client.firm_id, **lines).values("entry_id")
    found = list(JournalEntry.objects.select_for_update().filter(firm_id=client.firm_id, pk__in=wanted).order_by("entry_date"))
    if found and editing.is_locked(found[0]):
        raise ConsolidateError(
            f"There are entries inside books signed off through {editing.locked_through(client.pk):%d-%m-%Y}. "
            "Reopen the books first, or keep the two apart."
        )
    return found


class _Log:
    """The entries about to change, as they were; written to the change log with what they became."""

    def __init__(self, entries, actor, note: str):
        self.before = [(e, editing.snapshot(e)) for e in entries]
        self.actor, self.note = actor, note

    def write(self) -> int:
        for entry, before in self.before:
            editing.record_change(entry, ChangeAction.EDITED, actor=self.actor, before=before, after=editing.snapshot(entry), note=self.note)
        return len(self.before)


def _join_lines(entries, ledger) -> None:
    """Two lines of one entry that are now on one ledger become one line, where nothing hangs on either of them."""
    lines = JournalLine.objects.filter(entry__in=entries, ledger_account=ledger, party__isnull=True).prefetch_related("allocations", "cost_centre_tags")
    same = defaultdict(list)
    for line in lines:
        if not line.allocations.all() and not line.cost_centre_tags.all():
            same[(line.entry_id, line.direction, line.rcm, line.tds_section)].append(line)
    for first, *rest in same.values():
        if rest:
            JournalLine.objects.filter(pk=first.pk).update(
                amount_paise=first.amount_paise + sum(x.amount_paise for x in rest), signed_paise=first.signed_paise + sum(x.signed_paise for x in rest)
            )
            JournalLine.objects.filter(pk__in=[x.pk for x in rest]).delete()


def _ledger_into(source: LedgerAccount, keep: LedgerAccount) -> None:
    """The ledger's own records (not its journal lines), then the ledger itself."""
    if source.group != keep.group:
        raise ConsolidateError(f"{source.name} and {keep.name} are in different groups, so they are not one ledger.")
    if source.tally_name and keep.tally_name and plain(source.tally_name) != plain(keep.tally_name):
        raise ConsolidateError(f"The client's Tally keeps {source.name} and {keep.name} as two ledgers. Make them one in Tally first.")
    if source.assets.exists() or source.budgets.exists() or hasattr(source, "employee_record"):
        raise ConsolidateError(f"{source.name} has an asset, a budget or an employee on it, so it is kept.")
    if source.openings.exists() and editing.locked_through(source.client_id) is not None:
        raise ConsolidateError(f"{source.name} has an opening balance in books that are signed off.")
    for opening in source.openings.all():
        same_year = LedgerOpening.objects.filter(ledger=keep, financial_year=opening.financial_year).first()
        if same_year is None:
            LedgerOpening.objects.filter(pk=opening.pk).update(ledger=keep)
        else:
            LedgerOpening.objects.filter(pk=same_year.pk).update(signed_paise=same_year.signed_paise + opening.signed_paise)
            opening.delete()
    _move(source, keep, done=frozenset({"JournalLine", "LedgerOpening", "FixedAsset", "Budget"}))
    if source.tally_name and not keep.tally_name:
        keep.tally_name, keep.tally_group_path = source.tally_name, source.tally_group_path
        # Tally knows it by that name, and a later import looks for it by that name.
        keep.name, source_name = source.name, keep.name
        source.name = f"{source_name} ({source.pk})"[:255]
        source.save(update_fields=["name"])
        keep.save(update_fields=["name", "tally_name", "tally_group_path"])


def former_ledgers(client) -> dict[str, LedgerAccount]:
    """The names of ledgers that were made one with another, as Tally compares names, and the ledger each now is.

    A later Tally file still has the old name; it must land on the kept ledger, not open the old one again.
    """
    into: dict[str, tuple[str, list[str]]] = {}
    log = MasterChange.objects.filter(firm_id=client.firm_id, client=client, kind="LEDGER", action="REMOVED", after__has_key="made_one_with_id")
    for change in log:
        into[str(change.object_id)] = (change.after["made_one_with_id"], change.after.get("names") or [])
    if not into:
        return {}
    live = {str(x.pk): x for x in LedgerAccount.objects.filter(firm_id=client.firm_id, client=client)}
    out = {}
    for kept, names in into.values():
        while kept in into:  # the one it went into may itself have gone into another since; nothing goes into what is gone, so this ends
            kept = into[kept][0]
        if kept in live:
            out.update({normal_name(n): live[kept] for n in names})
    return out


def _ledger_gone(ledger: LedgerAccount, keep: LedgerAccount, names: list[str], actor) -> None:
    before, pk = {**master_snapshot(ledger, LEDGER_FIELDS), "name": names[0]}, ledger.pk
    ledger.delete()
    after = {"made_one_with": keep.name, "made_one_with_id": str(keep.pk), "names": list(dict.fromkeys(names))}
    record_master_change(keep.client, "LEDGER", pk, "REMOVED", label=f"{names[0]}, made one with {keep.name}"[:255], before=before, after=after, actor=actor)


def _removed(record, kind: str, fields, keep, actor, name: str) -> None:
    before = master_snapshot(record, fields)
    pk, client = record.pk, record.client
    record.delete()
    kept = getattr(keep, "canonical_name", None) or keep.name
    record_master_change(client, kind, pk, "REMOVED", label=f"{name}, made one with {kept}"[:255], before=before, after={"made_one_with": kept}, actor=actor)


@transaction.atomic
def merge_ledger(source: LedgerAccount, keep: LedgerAccount, *, actor=None) -> int:
    _same_client(source, keep)
    if source.is_party_account or keep.is_party_account:
        raise ConsolidateError("A party's own account is made one with its party, under Parties.")
    if source.is_bank_or_cash or keep.is_bank_or_cash or LedgerStatus.ACTIVE not in (source.status, keep.status) or keep.status != LedgerStatus.ACTIVE:
        raise ConsolidateError("Bank and cash ledgers, and ledgers not in use, are not made one here.")
    name, names = source.name, [source.name, keep.name]
    entries = _entries(source.client, ledger_account=source)
    log = _Log(entries, actor, f"{name} was made one with {keep.name}.")
    _ledger_into(source, keep)
    JournalLine.objects.filter(ledger_account=source).update(ledger_account=keep)
    _join_lines(entries, keep)
    done = log.write()
    _ledger_gone(source, keep, names, actor)
    return done


def remember_name(party: Party, name: str, *, user=None) -> None:
    """One more spelling of the party, in any script, so a bill that says it finds the party. Never taken from another party."""
    from classify.models import AliasSource
    from classify.parties import confirm_alias

    name = " ".join(str(name or "").split())[:255]
    if not name or plain(name) == plain(party.canonical_name):
        return
    if re.search(r"[A-Za-z]", name):
        confirm_alias(party.client, party, name, source=AliasSource.INVOICE, user=user)
        return
    # A bank's narration is compared in English letters; a name in its own script is kept as its own letters, which none can equal.
    PartyAlias.objects.get_or_create(
        firm_id=party.firm_id, client_id=party.client_id, alias_normalised=plain(name)[:255],
        defaults={"party": party, "alias_display": name, "source": AliasSource.INVOICE, "confirmed_by": user},
    )


@transaction.atomic
def merge_party(source: Party, keep: Party, *, actor=None) -> int:
    _same_client(source, keep)
    if _clash(source, keep):
        raise ConsolidateError(f"{source.canonical_name} and {keep.canonical_name} have two different GSTINs, so they are two parties.")
    name, client = source.canonical_name, source.client
    before = master_snapshot(keep, PARTY_FIELDS)
    entries = _entries(client, party=source)
    if source.ledger_id:
        entries = list({e.pk: e for e in (*entries, *_entries(client, ledger_account=source.ledger))}.values())
    log = _Log(entries, actor, f"{name} was made one with {keep.canonical_name}.")

    # Filled in from the duplicate, never over what the kept one has.
    for column in ("gstin_enc", "gstin_hash", "pay_account_enc", "pay_account_last4", "pay_ifsc", "pay_account_name", "udyam_no", "tds_section"):
        if getattr(source, column) and not getattr(keep, column):
            setattr(keep, column, getattr(source, column))
    keep.msme = keep.msme or source.msme
    keep.rcm_default = keep.rcm_default or source.rcm_default
    if source.role != keep.role:
        keep.role = PartyRole.BOTH

    old_ledger, source.ledger = source.ledger, None
    source.save(update_fields=["ledger"])
    if old_ledger is not None and keep.ledger_id is None:
        keep.ledger, old_ledger = old_ledger, None
    keep.save()
    for bill in Bill.objects.filter(firm_id=client.firm_id, party=source):
        moved = {"party": keep}
        if bill.kind in (BillKind.PURCHASE, BillKind.DEBIT_NOTE):
            # An unregistered supplier's bill is known by who the supplier is, so the same number again is still refused.
            moved["invoice_key"] = invoice_key(client.firm_id, supplier_identity(keep.gstin, keep.pk), bill.reference)
        Bill.objects.filter(pk=bill.pk).update(**moved)
    JournalLine.objects.filter(entry__client=client, party=source).update(party=keep)
    if old_ledger is not None:
        if old_ledger.group != keep.ledger.group:
            # One who both buys and sells: the account keeps the side it was first used on.
            LedgerAccount.objects.filter(pk=old_ledger.pk).update(group=keep.ledger.group)
            old_ledger.refresh_from_db()
        names = [old_ledger.name, keep.ledger.name]
        _ledger_into(old_ledger, keep.ledger)
        JournalLine.objects.filter(ledger_account=old_ledger).update(ledger_account=keep.ledger)
        _ledger_gone(old_ledger, keep.ledger, names, actor)
    _move(source, keep, done=frozenset({"Bill", "JournalLine"}))
    done = log.write()
    _removed(source, "PARTY", PARTY_FIELDS, keep, actor, name)
    remember_name(keep, name, user=actor)
    record_master_change(client, "PARTY", keep.pk, "EDITED", label=keep.canonical_name, before=before, after=master_snapshot(keep, PARTY_FIELDS), actor=actor)
    return done


@transaction.atomic
def merge_item(source: StockItem, keep: StockItem, *, actor=None) -> int:
    _same_client(source, keep)
    if source.unit and keep.unit and source.unit.casefold() != keep.unit.casefold():
        raise ConsolidateError(
            f"{source.name} is counted in {source.unit} and {keep.name} in {keep.unit}. Give them one unit first, or their quantities cannot be added."
        )
    name, before = source.name, master_snapshot(keep, ITEM_FIELDS)
    for column in ("unit", "hsn_sac", "gst_rate", "reorder_level", "size", "packs_per_unit"):
        if not getattr(keep, column) and getattr(source, column):
            setattr(keep, column, getattr(source, column))
    done, spare = 0, []
    for side in ("purchase_ledger", "sales_ledger"):
        theirs, ours = getattr(source, side), getattr(keep, side)
        if theirs is not None and ours is None:
            setattr(keep, side, theirs)
        elif theirs is not None and theirs.pk != ours.pk:
            spare.append((theirs, ours))
    keep.aliases = list(dict.fromkeys([*(keep.aliases or []), name, *(source.aliases or [])]))
    keep.save()
    _move(source, keep, done=frozenset())
    _removed(source, "ITEM", ITEM_FIELDS, keep, actor, name)
    for theirs, ours in spare:
        # A general ledger that other products are on too stays; only one opened for this product goes.
        if not StockItem.objects.filter(purchase_ledger=theirs).exists() and not StockItem.objects.filter(sales_ledger=theirs).exists() and _ours(theirs):
            done += merge_ledger(theirs, ours, actor=actor)
    record_master_change(keep.client, "ITEM", keep.pk, "EDITED", label=keep.name, before=before, after=master_snapshot(keep, ITEM_FIELDS), actor=actor)
    return done


def _ours(ledger: LedgerAccount) -> bool:
    """Opened by the system for a product, and not a name the client's Tally knows."""
    return not _in_tally(ledger) and _SYSTEM_NAME.match(ledger.name) is not None


def _in_tally(ledger: LedgerAccount) -> bool:
    return bool(ledger.tally_name) or JournalLine.objects.filter(ledger_account=ledger, entry__tally_voucher__isnull=False).exists()


MERGERS = {PARTY: (Party, merge_party), ITEM: (StockItem, merge_item), LEDGER: (LedgerAccount, merge_ledger)}


def merge(kind: str, source, keep, *, actor=None) -> int:
    """Make ``source`` one with ``keep``; how many entries moved. What the database refuses is said in words."""
    try:
        with transaction.atomic():
            return MERGERS[kind][1](source, keep, actor=actor)
    except DatabaseError as exc:
        logger.info("consolidate refused by the database: %s", type(exc).__name__)
        raise ConsolidateError(
            "These two could not be made one: each has something the other also has (often the same bill number booked on both), "
            "or the books are signed off. Check for a bill entered twice."
        ) from exc


@transaction.atomic
def merge_all(kind: str, others: list, keep, *, actor=None) -> int:
    """All of them, or none."""
    moved = 0
    for other in others:
        keep.refresh_from_db()
        moved += merge(kind, other, keep, actor=actor)
    return moved


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------


def tidy_names(client, *, actor=None) -> list[tuple[str, str]]:
    """Products this system named, and their ledgers, written the one way. A name Tally knows is never changed.

    The old name stays as another name of the product, so an old bill and the stock register still find it.
    """
    changed = []
    ledgers = {x.name for x in LedgerAccount.objects.filter(firm_id=client.firm_id, client=client)}
    items = list(StockItem.objects.filter(firm_id=client.firm_id, client=client).select_related("purchase_ledger", "sales_ledger"))
    # One a person added, or that came from Tally, has its making in the audit trail: its name is theirs.
    theirs = set(MasterChange.objects.filter(firm_id=client.firm_id, object_id__in=[i.pk for i in items], action="CREATED").values_list("object_id", flat=True))
    names = {i.name for i in items}
    sided = {x.pk for i in items for x in (i.purchase_ledger, i.sales_ledger) if x is not None and _SYSTEM_NAME.match(x.name)}
    in_tally = set(
        JournalLine.objects.filter(ledger_account__in=sided, entry__tally_voucher__isnull=False).values_list("ledger_account_id", flat=True).distinct()
    )
    for item in items:
        sides = [x for x in (item.purchase_ledger, item.sales_ledger) if x is not None]
        if item.pk in theirs or not sides or not all(x.pk in sided and not x.tally_name and x.pk not in in_tally for x in sides):
            continue
        new = tidy(item.name)
        before = master_snapshot(item, ITEM_FIELDS)
        if new.name != item.name and new.name not in names:
            names.add(new.name)
            changed.append((item.name, new.name))
            item.aliases = list(dict.fromkeys([*(item.aliases or []), item.name]))
            item.name, item.size, item.packs_per_unit = new.name[:200], item.size or new.size[:24], item.packs_per_unit or new.packs
            item.save()
            record_master_change(client, "ITEM", item.pk, "EDITED", label=item.name, before=before, after=master_snapshot(item, ITEM_FIELDS), actor=actor)
        for ledger in sides:
            wanted = f"{ledger.name.split(' - ', 1)[0]} - {item.name}"[:120]
            if wanted != ledger.name and wanted not in ledgers:
                was = master_snapshot(ledger, LEDGER_FIELDS)
                ledgers.add(wanted)
                changed.append((ledger.name, wanted))
                ledger.name = wanted
                ledger.save(update_fields=["name"])
                record_master_change(client, "LEDGER", ledger.pk, "EDITED", label=wanted, before=was, after=master_snapshot(ledger, LEDGER_FIELDS), actor=actor)
    return changed


def run(client, *, actor=None) -> int:
    """Make one whatever is surely one, and tidy the names. One that is refused is left for a person and stops nothing."""
    if not getattr(settings, "AUTO_CONSOLIDATE", True):
        return 0
    made = 0
    try:
        with transaction.atomic():
            for look in (lambda: duplicate_parties(client, alike=False), lambda: duplicate_items(client, alike=False), lambda: duplicate_ledgers(client)):
                for found in look():
                    if not found.sure:
                        continue
                    for other in found.others:
                        try:
                            merge(found.kind, other, found.keep, actor=actor)
                            made += 1
                        except ConsolidateError as exc:
                            logger.info("left apart: %s", type(exc).__name__)
            tidy_names(client, actor=actor)
    except DatabaseError:
        logger.exception("consolidating after a booking failed; the bill is not affected")
    return made
