"""Saying what is wrong with a statement whose balances do not follow, in terms of the file a person is holding.

"The balance breaks at transaction 290" is true and helps nobody. What actually happened is nearly always one of a few things: several
statements were joined into one PDF and two of them print the same day, or a stretch of dates is in none of them, or the bank stopped
printing after a fixed number of entries. Each can be told from the rows themselves, and each has a different thing to do about it.

Nothing here changes what is accepted. It runs only after the arithmetic has refused the file, and only words come out of it.
"""

from __future__ import annotations

import re

from core.money import format_inr

from .columns import ColumnMap, _chain_breaks, as_date, as_paise, collapse, signed_amount

REPEATED, GAP, ORDER, ROW, CUT_SHORT = "repeated", "gap", "order", "row", "cut_short"

#: The most problems listed. A file with more is not going to be repaired one line at a time.
MAX_PROBLEMS = 12
#: A quiet account skips days, and one misread amount beside a skipped day is not a missing period. Past this many days it is more likely one.
GAP_DAYS = 7

_PRINTED_PERIOD = re.compile(
    r"\bfrom\s*:?\s*(\d{1,2}[ /-](?:\d{1,2}|[A-Za-z]{3})[ /-]\d{4})\s*(?:to|-)\s*:?\s*(\d{1,2}[ /-](?:\d{1,2}|[A-Za-z]{3})[ /-]\d{4})", re.IGNORECASE
)
#: SBI's own words when a download stops at its limit.
_CUT_SHORT = re.compile(r"number of transactions in this statement exceeds (\d{1,6}) entries", re.IGNORECASE)


def _day(date) -> str:
    return f"{date:%d-%m-%Y}" if date else "an unreadable date"


def _entries(count: int) -> str:
    return f"{count} transaction{'' if count == 1 else 's'}"


def explain(rows, mapping: ColumnMap, *, liability: bool = False) -> list[dict]:
    """Each place the balance stops following, as ``{"kind", "message"}``, in the order they appear in the file.

    Empty when so much fails to follow that the columns themselves are in doubt: then no single row is to blame.
    """
    breaks, _, _ = _chain_breaks(rows, mapping, liability)
    if not breaks or len(breaks) > max(3, len(rows) // 20) or len(breaks) * 2 >= len(rows):
        return []

    dates = [as_date(mapping.get(row, "date")) for row in rows]
    amounts = [signed_amount(row, mapping) for row in rows]
    balances = [as_paise(mapping.get(row, "balance")) for row in rows]
    # Date, amount and the balance after it: two different transactions do not share all three.
    keys = list(zip(dates, amounts, balances, strict=True))
    seen: dict[tuple, list[int]] = {}
    for index, key in enumerate(keys):
        if None not in key:
            seen.setdefault(key, []).append(index)

    problems = []
    for at in breaks:
        repeated = max((_run(keys, earlier, at) for earlier in seen.get(keys[at], ()) if earlier < at), default=0)
        if repeated:
            first, last = dates[at], dates[at + repeated - 1]
            when = f"on {_day(first)}" if first == last else f"from {_day(first)} to {_day(last)}"
            total = sum(abs(a) for a in amounts[at : at + repeated])
            problems.append(_problem(REPEATED, f"{_entries(repeated)} {when} {'is' if repeated == 1 else 'are'} in the file twice ({format_inr(total)} in all)."))
            continue
        before, after = dates[at - 1], dates[at]
        held, now, moved = balances[at - 1], balances[at], amounts[at]
        if None in (before, after, held, now, moved):
            problems.append(_problem(ROW, f"Transaction {at + 1} ({_day(after)}) could not be read in full."))
            continue
        opens = now + moved if liability else now - moved
        if (after - before).days > GAP_DAYS:
            problems.append(_problem(GAP, (
                f"Transactions seem to be missing between {_day(before)} and {_day(after)}: the balance goes from {format_inr(held)} "
                f"to {format_inr(opens)} with nothing in the file to explain it."
            )))
        elif after < before:
            problems.append(_problem(ORDER, f"The dates go back from {_day(before)} to {_day(after)}, and the balance does not carry on."))
        else:
            note = collapse(mapping.get(rows[at], "narration"))[:40]
            problems.append(_problem(ROW, (
                f"At transaction {at + 1} ({_day(after)}{f', {note}' if note else ''}) the balance before it should be "
                f"{format_inr(opens)}, but the row above ends at {format_inr(held)}. A row may be missing or misread there."
            )))
    return problems[:MAX_PROBLEMS]


def _problem(kind: str, message: str) -> dict:
    return {"kind": kind, "message": message}


def _run(keys, earlier: int, at: int) -> int:
    """How many rows from ``at`` repeat, in order, the rows from ``earlier``."""
    count = 0
    while at + count < len(keys) and earlier + count < at and keys[at + count] == keys[earlier + count]:
        count += 1
    return count


def printed_period(text: str):
    """The first "from ... to ..." printed in ``text``, as two dates, or ``None``."""
    for match in _PRINTED_PERIOD.finditer(" ".join((text or "").split())):
        start, end = as_date(match.group(1)), as_date(match.group(2))
        if start and end and start <= end:
            return start, end
    return None


def is_cut_short(text: str) -> bool:
    return _CUT_SHORT.search(" ".join((text or "").split())) is not None


def cut_short(text: str) -> list[dict]:
    """The periods the bank stopped printing before their end, going by its own note, as ``{"limit", "from", "to"}`` (ISO dates).

    A period that another statement in the same file carries on to its end is left out: the rest is there.
    """
    text = " ".join((text or "").split())
    periods = [
        (match.start(), start, end)
        for match in _PRINTED_PERIOD.finditer(text)
        if (start := as_date(match.group(1))) and (end := as_date(match.group(2))) and start <= end
    ]
    found = []
    for note in _CUT_SHORT.finditer(text):
        above = [p for p in periods if p[0] < note.start()]
        if not above:
            found.append({"limit": int(note.group(1)), "from": None, "to": None})
            continue
        place, start, end = above[-1]
        if any(p > place and s <= end and e >= end and s > start for p, s, e in periods):
            continue
        found.append({"limit": int(note.group(1)), "from": start.isoformat(), "to": end.isoformat()})
    return found


def cut_short_problems(text: str) -> list[dict]:
    import datetime

    out = []
    for part in cut_short(text):
        when = ""
        if part["from"]:
            start, end = (datetime.date.fromisoformat(part[k]) for k in ("from", "to"))
            when = f" for {_day(start)} to {_day(end)}"
        out.append(_problem(CUT_SHORT, f"The bank stopped the statement{when} at {part['limit']} entries, so its last transactions may not be in the file."))
    return out
