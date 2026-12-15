# Handwritten bills in any language: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A handwritten bill in any script fills in the form instead of coming back empty or wrong.

**Architecture:** Prompt change in `ledger/invoice_vision.py`; tolerant value parsing in `ledger/invoice_reader.py` (model path);
two new detail labels in the bill dialog. Same model, one call, same checks.

**Tech Stack:** Django/pytest, React (one label list).

**Spec:** `docs/superpowers/specs/2026-12-15-handwritten-any-language-bills-design.md`

## Global Constraints

- Same configured model; no new provider; no second call.
- Never invent a figure; anything derived is said so in `details` and flagged in `unsure`.

## Review Focus

Found in the real samples (WhatsApp photos of Mauli's cash chits, 2026-12-14):

- `41,905=76` / `1047=62` means 41905.76 / 1047.62, not 41 lakh. Pinned in Task 1.
- `41100 =` / `44000=00` / `500/-` are whole rupees and never negative (`/-` must not read as minus). Task 1.
- Devanagari digits `१२५०` in an amount or a date. Task 1.
- `१५ नोव्हेंबर २०२६`, `5 डिसेंबर 26` as dates. Task 1.
- A tax invoice where the model missed taxable but read tax: total-only rule must NOT fire. Task 2.

---

### Task 1: tolerant amounts, digits and dates (`ledger/invoice_reader.py`)

- [ ] Tests in `ledger/tests/test_invoice_vision.py`: `_money_value("41,905=76") == 4190576`, `"44000=00" -> 4400000`,
  `"41100 =" -> 4110000`, `"500/-" -> 50000`, `"१२५०.५०" -> 125050`; `_parse_date("१५ नोव्हेंबर २०२६") == date(2026,11,15)`,
  `_parse_date("5 डिसेंबर 26") == date(2026,12,5)`, `_parse_date("०७-११-२६") == date(2026,11,7)`, Hindi `"3 जनवरी 2026"`.
- [ ] Implement `_ascii_digits(text: str) -> str` (any Unicode decimal digit to 0-9), used by `_money_value`, `_paise`,
  `_parse_date`, `_quantity`; handwritten separators handled in `_money_value` only; Devanagari month names in `_parse_date`.

### Task 2: total-only bills and original names (`ledger/invoice_reader.py`)

- [ ] Tests: total only, no tax -> taxable = total less round-off and charges, `details["taxable_note"]` set, `"taxable" in unsure`,
  arithmetic check passes; tax present but taxable missing -> taxable stays None; `supplier_name_original` and
  `buyer_name_original` kept in `details`.
- [ ] Implement in `reading_from_fields`; add both keys to `_DETAIL_TEXT` (120).

### Task 3: prompt and schema (`ledger/invoice_vision.py`), labels (`web/src/features/bills/VoucherDialog.tsx`)

- [ ] Test: instruction mentions handwriting and `=` separators; schema requires `supplier_name_original`, `buyer_name_original`.
- [ ] Add a handwriting paragraph to `INSTRUCTION`; add the two keys to `_TEXT_KEYS`; add labels for the two names and `taxable_note`.

### Task 4: verify

- [ ] `pytest ledger/tests/test_invoice_vision.py ledger/tests/test_invoice_reader*.py`, then the ledger suite; `npx tsc` in web.
- [ ] Live read of the sample photos needs the server's vision model key (local `.env` has a text-only Groq model): user's call.
