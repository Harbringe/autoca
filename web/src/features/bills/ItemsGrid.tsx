// The bill's lines as a ruled grid. A column is there when the bill fills it; the rest of a line opens under it from the arrow.

import { ChevronDown, ChevronRight, Columns3, Plus, X } from 'lucide-react'
import { Fragment, useEffect, useId, useRef, useState } from 'react'
import type { StockItem } from '@/api/queries/stockItems'
import { Pager, usePaged } from '@/components/ca/Pager'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/controls'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { parseRupees } from '@/lib/format'
import { cn } from '@/lib/utils'
import { blankLine, columnsFor, LINE_COLUMNS, type LineColumn, type LineKey, type ReadItem } from './billLines'

const LINES_PER_PAGE = 10
const PERCENT = /^\d{1,3}(\.\d*)?$/
const cellInput =
  'h-8 w-full min-w-0 rounded-sm border border-transparent bg-transparent px-2 text-sm hover:border-input focus:border-ring focus:bg-background focus:outline-none'

const asText = (item: ReadItem, column: LineColumn): string => {
  const value = item[column.key]
  if (value === null || value === undefined) return ''
  return column.kind === 'money' ? ((value as number) / 100).toFixed(2) : String(value)
}

/** One box. An amount is kept as typed while the person is in it, and taken as soon as it can be read. */
function Cell({ item, column, label, list, onEdit }: { item: ReadItem; column: LineColumn; label: string; list?: string; onEdit: (patch: Partial<ReadItem>) => void }) {
  const [draft, setDraft] = useState<string | null>(null)
  // The item reads as the product alone, its size and packing being in their own columns. In the box it is the whole name, which is what
  // is kept and what the list of products is searched by.
  const [inside, setInside] = useState(false)
  const short = column.key === 'description' && !inside ? item.product : ''
  const number = column.kind === 'money' || column.kind === 'percent'
  const typed = draft?.trim() ?? ''
  const unreadable = typed !== '' && (column.kind === 'money' ? parseRupees(typed) === null : !PERCENT.test(typed) || Number(typed) > 100)
  function change(text: string) {
    if (!number) return onEdit({ [column.key]: text })
    setDraft(text)
    const value = text.trim()
    if (!value) return onEdit({ [column.key]: null })
    if (column.kind === 'money') {
      const paise = parseRupees(value)
      if (paise !== null) onEdit({ [column.key]: paise })
    } else if (PERCENT.test(value) && Number(value) <= 100) onEdit({ [column.key]: Number(value) })
  }
  return (
    <input
      aria-label={label}
      aria-invalid={unreadable || undefined}
      autoComplete="off"
      list={list}
      inputMode={column.kind === 'text' ? undefined : 'decimal'}
      maxLength={column.max}
      title={column.kind === 'text' ? asText(item, column) : undefined}
      className={cn(cellInput, column.kind !== 'text' && 'num text-right', unreadable && 'border-destructive')}
      value={draft ?? (short || asText(item, column))}
      onFocus={() => setInside(true)}
      onBlur={() => {
        setDraft(null)
        setInside(false)
      }}
      onChange={(e) => change(e.target.value)}
    />
  )
}

export function ItemsGrid({
  items,
  products,
  onEdit,
  onChange,
}: {
  items: ReadItem[]
  /** The client's own products, offered as the item is typed. */
  products: StockItem[]
  onEdit: (index: number, patch: Partial<ReadItem>) => void
  /** Lines added or removed. */
  onChange: (items: ReadItem[]) => void
}) {
  const id = useId()
  const [chosen, setChosen] = useState<Partial<Record<LineKey, boolean>>>({})
  const [open, setOpen] = useState<ReadonlySet<number>>(new Set())
  const paged = usePaged(items, 'lines', LINES_PER_PAGE)
  const columns = columnsFor(items, chosen)
  const rest = LINE_COLUMNS.filter((c) => !columns.includes(c))
  const first = (paged.page - 1) * LINES_PER_PAGE
  // A line just added is turned to once it is there: it may have started a new page.
  const added = useRef(false)
  useEffect(() => {
    if (!added.current) return
    added.current = false
    paged.reveal(items.length - 1)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [items.length])

  const edit = (index: number, column: LineColumn) => (patch: Partial<ReadItem>) => {
    // A product picked from the list brings its size, packing, unit, HSN and GST rate, where the line has none.
    const product = column.key === 'description' ? products.find((p) => p.name === patch.description) : undefined
    const item = items[index]!
    onEdit(index, {
      ...patch,
      ...(product
        ? { product: product.product, pack_size: product.size ?? '', packing: product.packing ?? '', per_box: product.packs_per_unit ? String(product.packs_per_unit) : '' }
        : {}),
      ...(product?.unit && !item.unit ? { unit: product.unit } : {}),
      ...(product?.hsn_sac && !item.hsn_sac ? { hsn_sac: product.hsn_sac } : {}),
      ...(product?.gst_rate && item.gst_rate == null ? { gst_rate: Number(product.gst_rate) } : {}),
    })
  }
  const labelOf = (column: LineColumn, index: number) => `${column.label} of line ${index + 1}`

  return (
    <section aria-label="Items" className="min-w-0">
      <div className="mb-2 flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-heading">Items</h3>
        <Popover>
          <PopoverTrigger asChild>
            <Button size="sm" variant="outline">
              <Columns3 /> Columns
            </Button>
          </PopoverTrigger>
          <PopoverContent align="end" className="grid max-h-80 w-52 gap-1.5 overflow-y-auto p-3" aria-label="Columns to show">
            {LINE_COLUMNS.filter((c) => c.key !== 'description').map((c) => (
              <Checkbox key={c.key} label={c.label} checked={columns.includes(c)} onChange={(e) => setChosen({ ...chosen, [c.key]: e.target.checked })} />
            ))}
          </PopoverContent>
        </Popover>
      </div>

      <div className="relative overflow-x-auto rounded-lg border">
        <table className="w-full border-collapse text-sm">
          <caption className="sr-only">Lines on the bill</caption>
          <thead>
            <tr className="bg-table-head text-left text-xs text-table-head-foreground">
              <th scope="col" className="w-14 whitespace-nowrap border-r px-2 py-2 font-semibold">Sr no.</th>
              {columns.map((c) => (
                <th key={c.key} scope="col" className={cn('whitespace-nowrap border-r px-2 py-2 font-semibold', c.kind !== 'text' && 'text-right', c.key === 'description' && 'w-full')}>
                  {c.label}
                </th>
              ))}
              <th scope="col" className="w-9">
                <span className="sr-only">Remove</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {paged.items.map((item, offset) => {
              const index = first + offset
              const isOpen = open.has(index)
              const read = item.read_description && item.read_description !== item.description ? item.read_description : ''
              return (
                <Fragment key={index}>
                  <tr className="border-t">
                    <td className="border-r px-1">
                      <button
                        type="button"
                        aria-expanded={isOpen}
                        aria-label={`The rest of line ${index + 1}`}
                        className="inline-flex items-center gap-1 rounded-sm px-1 py-1 text-muted-foreground hover:text-foreground"
                        onClick={() => setOpen(new Set(isOpen ? [...open].filter((n) => n !== index) : [...open, index]))}
                      >
                        {isOpen ? <ChevronDown className="size-4" aria-hidden /> : <ChevronRight className="size-4" aria-hidden />}
                        <span className="num">{index + 1}</span>
                      </button>
                    </td>
                    {columns.map((c) => (
                      <td key={c.key} className="border-r px-1 py-0.5">
                        {/* The width is on a box inside the cell: a table cell does not keep to a least width of its own. */}
                        <div className={c.width}>
                          <Cell item={item} column={c} label={labelOf(c, index)} list={c.key === 'description' ? `${id}-products` : undefined} onEdit={edit(index, c)} />
                        </div>
                      </td>
                    ))}
                    <td className="text-center">
                      <button
                        type="button"
                        aria-label={`Remove line ${index + 1}`}
                        className="rounded-sm p-1 text-muted-foreground hover:text-destructive"
                        onClick={() => {
                          setOpen(new Set())
                          onChange(items.filter((_, n) => n !== index))
                        }}
                      >
                        <X className="size-4" aria-hidden />
                      </button>
                    </td>
                  </tr>
                  {isOpen && (
                    <tr className="border-t bg-surface-2">
                      <td className="border-r" />
                      <td colSpan={columns.length + 1} className="p-3">
                        {read && <p className="mb-2 text-xs text-muted-foreground">Read from the bill as: {read}</p>}
                        {item.usual_quantity && item.usual_quantity !== item.quantity && (
                          <Button size="sm" variant="outline" className="mb-2" onClick={() => onEdit(index, { quantity: item.usual_quantity })}>
                            Usually {item.usual_quantity}
                          </Button>
                        )}
                        {item.gst_rate_derived && <p className="mb-2 text-xs text-muted-foreground">The GST rate was worked out from the tax; the line does not print it.</p>}
                        {rest.length > 0 ? (
                          <div className="grid max-w-3xl grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-4">
                            {rest.map((c) => (
                              <div key={c.key} className="text-xs text-muted-foreground">
                                <span aria-hidden>{c.label}</span>
                                <div className="mt-0.5 rounded-md border border-input bg-background text-foreground">
                                  <Cell item={item} column={c} label={labelOf(c, index)} onEdit={edit(index, c)} />
                                </div>
                              </div>
                            ))}
                          </div>
                        ) : (
                          <p className="text-xs text-muted-foreground">Every column is already showing.</p>
                        )}
                      </td>
                    </tr>
                  )}
                </Fragment>
              )
            })}
          </tbody>
        </table>
      </div>
      <datalist id={`${id}-products`}>
        {products.map((p) => (
          <option key={p.id} value={p.name} />
        ))}
      </datalist>

      <div className="mt-1 flex flex-wrap items-center justify-between gap-2 text-sm">
        <Button
          size="sm"
          variant="ghost"
          className="text-link"
          onClick={() => {
            added.current = true
            onChange([...items, { ...blankLine(), unit: items.at(-1)?.unit ?? '', gst_rate: items.at(-1)?.gst_rate ?? null }])
          }}
        >
          <Plus /> Add item
        </Button>
        {paged.paged ? (
          <Pager paged={paged} label="Lines on the bill" className="flex flex-wrap items-center gap-3 text-sm" />
        ) : (
          <span className="num text-muted-foreground">{items.length ? `Showing 1 to ${items.length} of ${items.length}` : 'No lines'}</span>
        )}
      </div>
    </section>
  )
}
