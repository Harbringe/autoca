# Handwritten bills in any language: always fill something in

Date: 2026-12-15. Size: a small change.

## Why

Handwritten bills (Marathi first, but any Indian language) come back "very dodgy": often an empty form. The accountant would
rather get a partly filled form to correct than nothing. Nothing changes about safety: a reading is still never booked on its own.

## Goals

- A handwritten bill in any script fills in whatever the page shows: party, date, bill number, total, lines.
- Native-script digits (Devanagari १२३, Gujarati, etc.) and month names in any language are understood.
- Names come out in English letters so they match party masters, with the original wording kept alongside.

## Non-goals / anti-goals

- No stronger or more expensive model (decided by the user): the configured model stays.
- No new provider (no separate handwriting service).
- No second fallback call (that was option B; not chosen).
- Never invent a figure: the model still copies; our side only converts digits and fills what follows from what was read.

## Approaches considered

- **A. Improve the single read (chosen, without the stronger model).** Prompt, parsing, resolution.
- B. A plus a small fallback read for essentials when the first read fails or is near empty. Not chosen.
- C. A dedicated handwriting service with the model on its text. Not chosen: new provider seeing client pages, new cost.

## The design

1. **Prompt** (`ledger/invoice_vision.py`): say the page may be handwritten and in any language or script. Every number and
   date is written with digits 0-9 whatever script the page uses. Names, addresses and line descriptions in English letters
   (transliterated, not translated, for names). A bill showing only a total and no tax: give the total, leave tax null.
   Mark anything hard to read in `unsure` rather than leaving it out.
2. **Original wording**: add `supplier_name_original` and `buyer_name_original` (as written, any script) to the schema, kept
   in the reading's details so the accountant can see what the page said.
3. **Parsing** (`ledger/invoice_reader.py`): before amounts and dates are parsed, convert any Unicode decimal digit to 0-9.
   Understand Marathi/Hindi month names (जानेवारी, फेब्रुवारी ... / जनवरी ...) in dates. A value still rejected stays in
   `rejected`, as today, so the accountant sees what was read and why it was not taken.
4. **Total-only bills**: when the page shows a total and no tax at all and no taxable value, set taxable to the total and say
   so in the details ("no tax shown; taxable taken as the total"), so the arithmetic check passes on a kacchi bill.
   The reading is still checked by a person before booking.
5. **Resolution**: PDF scans of invoices drawn at a higher DPI (builder to pick, around 200) if tests on real handwritten
   samples show small writing is being missed. Photos are already sent up to 2200 px on the long side.

## Left to the builder

- Exact prompt wording; the list of month names per language (at least Marathi and Hindi).
- Whether the DPI change is needed, from real samples.
- Tests: native digits in amounts and dates, Marathi month names, total-only bill, original names kept.

## Worth noting (config, the user's call)

- `LLM_TIMEOUT_SECONDS` is 30. A slow handwritten read that times out still gives an empty form; raising it is an env change
  on the server, not part of this code.
