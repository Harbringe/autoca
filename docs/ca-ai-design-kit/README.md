# CA.AI Design Kit

The approved look ("Crisp") and every component for the CA.AI web app, working, in light and dark. These are designs, not the app's code: nothing in `web/` uses them yet. Saved from the design canvas on 26 Dec 2026.

**To look at it:** open `index.html` in a browser. It needs the internet, for React and the Geist font. All names and figures are made up.

## Components

| Board | What is on it |
|---|---|
| [Pages to redesign](boards/Plan.dc.html) | Suggested order |
| [Foundations](boards/Basics.dc.html) | Colour, Type, Motion, What it is built with |
| [Buttons](boards/Buttons.dc.html) | Kinds, Saving |
| [Fields](boards/Fields.dc.html) | Text field, Amount field, Date field, Date range, GSTIN and PAN, Text area, Password field, Short form |
| [Choices and pickers](boards/Choices.dc.html) | Ledger picker, Select, Filter with many choices, Checkbox, Radio buttons and cards, Switch, Segmented control, Filter chips |
| [Tables](boards/Table.dc.html) | The working table, Grouped table, On a phone, Row that opens, Waiting, empty and failed, Pages |
| [Navigation](boards/Navigation.dc.html) | Side menu, Phone, Page header, Tabs, Client switcher, Year and period, Person menu, Stage tabs, Steps to signature |
| [Menus, dialogs and panels](boards/Overlays.dc.html) | Dropdown menu, Popover, Tooltip, Dialog, Confirm, Side panel, Command box, Phone sheet |
| [Messages and states](boards/Feedback.dc.html) | Toast, Notice bar, Status tag, Count and unread dot, Loading, Progress, Background job, Assistant at work, Autosave line, Empty states, Errors |
| [Cards and charts](boards/Charts.dc.html) | Money figure, Figure card, Statement card, Line chart, Bar chart, Progress of the books, Ring, Ranked bars, Ageing of money owed, Due dates, From opening to closing balance, No figures, or not yet |
| [Bookkeeping pieces](boards/Work.dc.html) | Upload area, Document viewer, Bill items grid, Match card, Debit and credit entry, Settling bills, Sign off, History of an entry |

The approved Dashboard, Review, Bills, GST and Trial Balance screens are in `boards/` too, each in light and dark (`Home`, `Review`, `Bills`, `Gst`, `Trial`).

## Files

- `boards/*.dc.html`: one file per board. **These are the originals.** Each holds its own styles, page and behaviour.
- `boards/canvas.json`: where each board sits on the canvas. `boards/support.js`: draws the boards.
- `kit.css`: the shared colours, sizes, buttons, tags, fields and motion. `pick.js`: the shared dropdown. Copies of these are already inside the boards; use them as the reference when building.

## Rules

- **Library:** keep what the app has (Radix/shadcn, Tailwind, TanStack Table, cmdk, Recharts, React Hook Form, Lucide), restyled to this kit. Motion is plain CSS.
- **Menu:** one side menu with two levels, the firm and the client. On a phone, a floating bottom bar.
- **Tables:** every column can be searched, including long lists inside a row. Totals stay whole. Amounts are never cut short.
- **Dropdowns:** always our own list, never the browser's. Long lists get a search.
- **Motion:** hover 120 to 180 ms, open 200 to 280 ms, close 140 ms. Light and dark change as a circle from the button. Nothing moves when the computer asks for less motion.
- **Words:** short messages that say what happened. Shortcut keys show on their own buttons.
- **Money and dates:** 1,84,500.00 and 30 Nov 2026.
