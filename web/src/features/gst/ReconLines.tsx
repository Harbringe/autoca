// A matched run as accountants read it: a summary by status, the invoices with portal and books side
// by side, the suppliers, and the credit notes. The same lines, in the same words, as the Excel.

import { Pencil } from 'lucide-react'
import { useMemo, useState, type ReactNode } from 'react'
import { messageOf } from '@/api/errors'
import type { GstLine, GstReport } from '@/api/types'
import { Money } from '@/components/ca/Money'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { GridTable, type GridColumn } from '@/components/ca/GridTable'
import { formatDate, formatPaise } from '@/lib/format'
import { cn } from '@/lib/utils'
import { DECISION_BADGE } from './logic'
import { bySource, byStatus, bySupplier, sumOf, toneOf, type Group, type SupplierTotals, type Tone } from './lines'

const TABS = ['Summary', 'Invoices', 'Supplier-wise', 'Credit notes'] as const
type Tab = (typeof TABS)[number]

const TONE: Record<Tone, string> = { good: 'text-success', warn: 'text-warning', bad: 'text-destructive', plain: 'text-heading' }

const figure = (paise: number | null) => (paise === null ? '' : formatPaise(paise, { symbol: false }))
const money = (paise: number | null) => <Money paise={paise} symbol={false} dash />

export function ReconLines({
  report,
  canPrepare,
  onOpen,
  editLabel,
  onEdit,
  onRemark,
  table4,
}: {
  report: GstReport
  canPrepare: boolean
  /** Open a line's decision dialog. */
  onOpen: (match: string) => void
  /** What the button that corrects the books' side says; blank for none. */
  editLabel: (line: GstLine) => string
  onEdit: (match: string) => void
  onRemark: (match: string, note: string) => Promise<unknown>
  /** The GSTR-3B table, shown under the summary. */
  table4: ReactNode
}) {
  const [tab, setTab] = useState<Tab>('Summary')
  const [status, setStatus] = useState<string>('All')
  const invoices = report.lines.filter((l) => !l.note)
  const notes = report.lines.filter((l) => l.note)
  const table = (lines: GstLine[], label: string, noun: string) =>
    lines.length === 0 ? (
      <Empty>Nothing with this status.</Empty>
    ) : (
      <LineTable lines={lines} resetKey={status} label={label} noun={noun} canPrepare={canPrepare} onOpen={onOpen} editLabel={editLabel} onEdit={onEdit} onRemark={onRemark} />
    )

  return (
    <section className="grid gap-3 [&>*]:min-w-0" aria-label="Reconciliation">
      <div role="tablist" aria-label="Views" className="no-print flex flex-wrap gap-1 border-b">
        {TABS.map((name) => (
          <button
            key={name}
            type="button"
            role="tab"
            aria-selected={tab === name}
            onClick={() => {
              setTab(name)
              setStatus('All')
            }}
            className={cn('-mb-px h-10 border-b-2 px-3 text-sm font-medium', tab === name ? 'border-primary text-heading' : 'border-transparent text-muted-foreground hover:text-foreground')}
          >
            {name}
          </button>
        ))}
      </div>

      {tab === 'Summary' && (
        <>
          <GroupTable
            caption="Invoices by status"
            first="Heads"
            rows={byStatus(invoices)}
            total={{ label: 'Total', ...sumOf(invoices) }}
            tone={(label) => TONE[toneOf(label)]}
            onShow={(label) => {
              setTab('Invoices')
              setStatus(label)
            }}
          />
          {bySource(invoices).length > 0 && <GroupTable caption="By books source" first="Books source" rows={bySource(invoices)} />}
          {notes.length > 0 && <GroupTable caption="Credit notes by status" first="Credit notes" rows={byStatus(notes).filter((g) => g.count > 0)} total={{ label: 'Total', ...sumOf(notes) }} tone={(label) => TONE[toneOf(label)]} />}
          <Credit report={report} />
          {table4}
        </>
      )}

      {tab === 'Invoices' && (
        <>
          <div className="no-print flex flex-wrap gap-1.5" role="group" aria-label="Filter by status">
            {['All', ...byStatus(invoices).filter((g) => g.count > 0).map((g) => g.label)].map((name) => (
              <button
                key={name}
                type="button"
                aria-pressed={status === name}
                onClick={() => setStatus(name)}
                className={cn('inline-flex h-8 items-center gap-1.5 rounded-md border bg-card px-2.5 text-[13px] hover:bg-hover', status === name && 'border-primary font-semibold')}
              >
                {name}
                <span className="num text-muted-foreground">{name === 'All' ? invoices.length : invoices.filter((l) => l.status === name).length}</span>
              </button>
            ))}
          </div>
          {table(invoices.filter((l) => status === 'All' || l.status === status), 'Invoices', 'Invoice')}
        </>
      )}

      {tab === 'Supplier-wise' && <Suppliers lines={invoices} />}
      {tab === 'Credit notes' && (notes.length === 0 ? <Empty>No credit notes in this run.</Empty> : table(notes, 'Credit notes', 'Note'))}
    </section>
  )
}

const Empty = ({ children }: { children: ReactNode }) => <p className="rounded-lg border border-dashed p-6 text-center text-sm text-muted-foreground">{children}</p>

const FIGURES: { key: 'portalTaxable' | 'portalTax' | 'booksTaxable' | 'booksTax' | 'difference'; header: string; priority?: 2 | 3 }[] = [
  { key: 'portalTaxable', header: 'Portal taxable ₹', priority: 3 },
  { key: 'portalTax', header: 'Portal GST ₹' },
  { key: 'booksTaxable', header: 'Books taxable ₹', priority: 3 },
  { key: 'booksTax', header: 'Books GST ₹' },
  { key: 'difference', header: 'GST difference ₹', priority: 2 },
]

function GroupTable({
  caption,
  first,
  rows,
  total,
  tone,
  onShow,
}: {
  caption: string
  first: string
  rows: Group[]
  total?: Group
  tone?: (label: string) => string
  onShow?: (label: string) => void
}) {
  const columns: GridColumn<Group>[] = [
    {
      key: 'label',
      header: first,
      cell: (g) =>
        onShow && g.count > 0 ? (
          <button type="button" aria-label={`Show ${g.label}`} onClick={() => onShow(g.label)} className={cn('text-left font-semibold underline underline-offset-2', tone?.(g.label))}>
            {g.label}
          </button>
        ) : (
          <span className={cn('font-semibold', g.count === 0 ? 'text-muted-foreground' : tone?.(g.label))}>{g.label}</span>
        ),
    },
    { key: 'count', header: 'Count', align: 'right', cell: (g) => <span className="num">{g.count}</span> },
    ...FIGURES.map(({ key, header, priority }) => ({ key, header, priority, align: 'right' as const, cell: (g: Group) => money(g[key]) })),
  ]
  const foot = total && (
    <tr>
      <td className="px-3 py-2">{total.label}</td>
      <td className="num px-3 py-2 text-right">{total.count}</td>
      {FIGURES.map(({ key, priority }) => (
        <td key={key} className={cn('px-3 py-2 text-right', priority === 3 && 'max-lg:hidden', priority === 2 && 'max-sm:hidden')}>
          {money(total[key])}
        </td>
      ))}
    </tr>
  )
  return <GridTable id="gst-groups" section="gst" compact whole caption={caption} columns={columns} rows={rows} rowKey={(g) => g.label} footer={foot} />
}

function Credit({ report }: { report: GstReport }) {
  const s = report.summary
  const rows = [
    { label: 'Eligible ITC', paise: s.eligible_paise },
    { label: 'Blocked credit (section 17(5))', paise: s.blocked_paise },
    { label: 'Not claimable, or not yet', paise: s.ineligible_paise },
    { label: 'Reverse-charge tax payable', paise: s.rcm_liability_paise },
    { label: 'In GSTR-2B, not in the books', paise: s.unclaimed_in_2b_paise },
  ]
  return (
    <GridTable
      id="gst-credit"
      section="gst"
      compact whole
      caption="Input tax credit"
      columns={[
        { key: 'label', header: 'Input tax credit', cell: (r) => r.label },
        { key: 'paise', header: 'Tax ₹', align: 'right', cell: (r) => <Money paise={r.paise} symbol={false} /> },
      ]}
      rows={rows}
      rowKey={(r) => r.label}
    />
  )
}

function Suppliers({ lines }: { lines: GstLine[] }) {
  const rows = useMemo(() => bySupplier(lines), [lines])
  const columns: GridColumn<SupplierTotals>[] = [
    { key: 'supplier', header: 'Supplier', sticky: true, optional: false, value: (r) => r.supplier, cell: (r) => <span className="font-medium text-heading">{r.supplier}</span> },
    { key: 'portalInvoices', header: 'Portal invoices', align: 'right', priority: 2, value: (r) => r.portalInvoices },
    { key: 'booksInvoices', header: 'Books invoices', align: 'right', priority: 2, value: (r) => r.booksInvoices },
    { key: 'portalTax', header: 'Portal GST ₹', align: 'right', value: (r) => r.portalTax, text: (r) => figure(r.portalTax), cell: (r) => money(r.portalTax) },
    { key: 'booksTax', header: 'Books GST ₹', align: 'right', value: (r) => r.booksTax, text: (r) => figure(r.booksTax), cell: (r) => money(r.booksTax) },
    { key: 'difference', header: 'Difference ₹', align: 'right', value: (r) => r.difference, text: (r) => figure(r.difference), cell: (r) => <span className={cn(Math.abs(r.difference) > 100 && 'font-semibold text-warning')}>{money(r.difference)}</span> },
  ]
  return (
    <GridTable id="gst-suppliers" section="gst" exportName="GST by supplier" caption="Suppliers, portal GST minus books GST" columns={columns} rows={rows} rowKey={(r) => r.supplier} />
  )
}

function Side({ tax, taxable }: { tax: number | null; taxable: number | null }) {
  if (tax === null) return <span className="text-faint">–</span>
  return (
    <span className="grid justify-items-end leading-tight">
      <Money paise={tax} symbol={false} />
      <span className="whitespace-nowrap text-xs text-muted-foreground">
        on <Money paise={taxable} symbol={false} />
      </span>
    </span>
  )
}

function LineTable({
  lines,
  resetKey,
  label,
  noun,
  canPrepare,
  onOpen,
  editLabel,
  onEdit,
  onRemark,
}: {
  lines: GstLine[]
  resetKey: string
  label: string
  noun: string
  canPrepare: boolean
  onOpen: (match: string) => void
  /** What the button that corrects the books' side says; blank for none. */
  editLabel: (line: GstLine) => string
  onEdit: (match: string) => void
  onRemark: (match: string, note: string) => Promise<unknown>
}) {
  const dates = (l: GstLine) => {
    if (l.portal_date && l.books_date && l.portal_date !== l.books_date) return `portal ${formatDate(l.portal_date)} · books ${formatDate(l.books_date)}`
    const one = l.portal_date ?? l.books_date
    return one ? formatDate(one) : ''
  }
  const columns: GridColumn<GstLine>[] = [
    {
      key: 'status',
      header: 'Status',
      value: (l) => l.status,
      text: (l) => [l.status, l.needs_decision ? 'Needs a decision' : l.decision ? DECISION_BADGE[l.decision as keyof typeof DECISION_BADGE] : ''].filter(Boolean).join(' '),
      cell: (l) => (
        <span className="grid w-[9.5rem] justify-items-start gap-1 whitespace-normal py-1">
          <span className={cn('font-semibold', TONE[toneOf(l.status)])}>{l.status}</span>
          {l.needs_decision && canPrepare ? (
            <Button
              size="sm"
              variant="secondary"
              aria-label={`Decide on ${l.number}`}
              onClick={(e) => {
                e.stopPropagation()
                onOpen(l.match)
              }}
            >
              Decide
            </Button>
          ) : l.needs_decision ? (
            <Badge tone="attention">Needs a decision</Badge>
          ) : l.decision ? (
            <Badge tone="done">{DECISION_BADGE[l.decision as keyof typeof DECISION_BADGE]}</Badge>
          ) : null}
          {l.status !== 'Matched' && editLabel(l) && (
            <Button size="sm" variant="secondary" aria-label={`${editLabel(l)}: ${l.number}`} onClick={(e) => { e.stopPropagation(); onEdit(l.match) }}>
              {editLabel(l)}
            </Button>
          )}
        </span>
      ),
    },
    {
      key: 'supplier',
      header: `Supplier and ${noun.toLowerCase()}`,
      optional: false,
      value: (l) => l.supplier,
      text: (l) => [l.supplier, l.gstin, l.number, dates(l), l.source].filter(Boolean).join(' '),
      cell: (l) => (
        <span className="block w-[11.5rem]">
          <span className="block truncate font-medium text-heading" title={`${l.supplier}${l.gstin ? ` · ${l.gstin}` : ''}`}>
            {l.supplier}
          </span>
          <span className="num block truncate">{l.number}</span>
          <span className="block whitespace-normal text-xs text-muted-foreground">{[dates(l), l.source || 'Not in the books'].filter(Boolean).join(' · ')}</span>
        </span>
      ),
    },
    // Each side in one column, the tax with its taxable value under it, so the remarks stay on screen.
    { key: 'portal', header: 'Portal GST ₹', align: 'right', value: (l) => l.portal_tax_paise, text: (l) => [figure(l.portal_tax_paise), figure(l.portal_taxable_paise)].join(' '), cell: (l) => <Side tax={l.portal_tax_paise} taxable={l.portal_taxable_paise} /> },
    { key: 'books', header: 'Books GST ₹', align: 'right', value: (l) => l.books_tax_paise, text: (l) => [figure(l.books_tax_paise), figure(l.books_taxable_paise)].join(' '), cell: (l) => <Side tax={l.books_tax_paise} taxable={l.books_taxable_paise} /> },
    { key: 'diff', header: 'GST difference ₹', align: 'right', priority: 2, value: (l) => (l.portal_tax_paise ?? 0) - (l.books_tax_paise ?? 0), text: (l) => figure((l.portal_tax_paise ?? 0) - (l.books_tax_paise ?? 0)), cell: (l) => money((l.portal_tax_paise ?? 0) - (l.books_tax_paise ?? 0)) },
    { key: 'remarks', header: 'Remarks', cell: (l) => <Remark line={l} canEdit={canPrepare} onSave={onRemark} /> },
  ]
  return <GridTable id="gst-lines" section="gst" caption={label} columns={columns} rows={lines} resetKey={resetKey} rowKey={(l) => l.match} onOpen={(l) => onOpen(l.match)} />
}

/** What the paper says about a line, which a person may replace. A saved remark is a permanent note on the invoice. */
function Remark({ line, canEdit, onSave }: { line: GstLine; canEdit: boolean; onSave: (match: string, note: string) => Promise<unknown> }) {
  const [text, setText] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)

  async function save() {
    const note = (text ?? '').trim()
    if (!note) return setProblem('Write the remark first.')
    setBusy(true)
    setProblem(null)
    try {
      await onSave(line.match, note)
      setText(null)
    } catch (e) {
      setProblem(messageOf(e))
    } finally {
      setBusy(false)
    }
  }

  // The row opens the decision dialog on click and on Enter or Space: none of that from in here.
  return (
    <div className="w-[15rem] whitespace-normal py-1 text-[13px] 2xl:w-[26rem]" onClick={(e) => e.stopPropagation()} onKeyDown={(e) => e.stopPropagation()}>
      {text === null ? (
        <span className="flex items-start gap-1.5">
          <span className="min-w-0 flex-1">{line.remarks || <span className="text-faint">–</span>}</span>
          {canEdit && (
            <button type="button" aria-label={`Edit remark for ${line.number}`} onClick={() => setText(line.remarks)} className="rounded p-1 text-muted-foreground hover:bg-hover hover:text-heading">
              <Pencil className="size-3.5" aria-hidden />
            </button>
          )}
        </span>
      ) : (
        <form
          className="grid gap-1.5"
          onSubmit={(e) => {
            e.preventDefault()
            void save()
          }}
        >
          <Input aria-label={`Remark for ${line.number}`} value={text} maxLength={2000} autoFocus onChange={(e) => setText(e.target.value)} />
          <p className="text-xs text-muted-foreground">A saved remark is kept for good, and the run can then no longer be deleted.</p>
          {problem && (
            <p role="alert" className="text-xs text-destructive">
              {problem}
            </p>
          )}
          <span className="flex gap-1.5">
            <Button type="submit" size="sm" loading={busy}>
              Save remark
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setText(null)} disabled={busy}>
              Cancel
            </Button>
          </span>
        </form>
      )}
    </div>
  )
}
