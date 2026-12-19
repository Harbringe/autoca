// What else the bill prints, a page at a time. Only pages with something on them are offered; a field the bill does not have is one
// search away under "Add detail".

import { ChevronLeft, ChevronRight, Plus } from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/controls'
import { DateInput } from '@/components/ui/date-input'
import { Input } from '@/components/ui/input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { cn } from '@/lib/utils'
import { detailGroups, type DetailField } from './billDetails'

const FIELDS_PER_PAGE = 8

interface AddGroup {
  name: string
  options: { key: string; label: string }[]
}

/** A searchable list to add something from, used for details and for charges. */
export function AddMenu({ label, groups, onAdd }: { label: string; groups: AddGroup[]; onAdd: (key: string) => void }) {
  const [open, setOpen] = useState(false)
  const [find, setFind] = useState('')
  const wanted = find.trim().toLowerCase()
  const left = groups.map((g) => ({ ...g, options: g.options.filter((o) => o.label.toLowerCase().includes(wanted)) })).filter((g) => g.options.length)
  const add = (key: string) => {
    setOpen(false)
    setFind('')
    onAdd(key)
  }
  if (groups.every((g) => g.options.length === 0)) return null
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button size="sm" variant="ghost" className="text-link">
          <Plus /> {label}
        </Button>
      </PopoverTrigger>
      {/* The field just added takes the focus, not the button. */}
      <PopoverContent align="end" className="w-64 p-2" aria-label={label} onCloseAutoFocus={(e) => e.preventDefault()}>
        <Input
          aria-label="Find a field"
          placeholder="Find a field"
          value={find}
          onChange={(e) => setFind(e.target.value)}
          onKeyDown={(e) => {
            if (e.key !== 'Enter') return
            // Inside the bill's form, where Enter would otherwise move on or save.
            e.preventDefault()
            e.stopPropagation()
            const only = left[0]?.options[0]
            if (only) add(only.key)
          }}
        />
        <div className="mt-1 max-h-64 overflow-y-auto">
          {left.map((g) => (
            <div key={g.name}>
              <p className="px-2 pt-2 text-xs text-muted-foreground">{g.name}</p>
              {g.options.map((o) => (
                <button key={o.key} type="button" className="block w-full rounded-sm px-2 py-1 text-left text-sm hover:bg-hover" onClick={() => add(o.key)}>
                  {o.label}
                </button>
              ))}
            </div>
          ))}
          {left.length === 0 && <p className="px-2 py-2 text-sm text-muted-foreground">No field by that name.</p>}
        </div>
      </PopoverContent>
    </Popover>
  )
}

function DetailInput({ field, id, value, invalid, onChange }: { field: DetailField; id: string; value: string; invalid: boolean; onChange: (value: string) => void }) {
  const shared = { id, 'aria-invalid': invalid || undefined, className: 'h-8', title: value }
  if (field.kind === 'choice') {
    const choices = field.choices ?? []
    return (
      <Select {...shared} value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">Not said</option>
        {value && !choices.some(([code]) => code === value) && <option value={value}>{value}</option>}
        {choices.map(([code, label]) => (
          <option key={code} value={code}>{label}</option>
        ))}
      </Select>
    )
  }
  if (field.kind === 'date') return <DateInput {...shared} value={value} onChange={(e) => onChange(e.target.value)} />
  return <Input {...shared} maxLength={field.max} autoComplete="off" value={value} onChange={(e) => onChange(e.target.value)} />
}

export const BOOKS = 'Books'

export function BillDetailsPanel({
  purchaseSide,
  details,
  onChange,
  errors,
  books,
  goTo,
}: {
  purchaseSide: boolean
  details: Record<string, string>
  onChange: (details: Record<string, string>) => void
  errors: Record<string, string>
  /** Where the bill is booked: its ledger, the client's GSTIN, the narration. Always the last page. */
  books: ReactNode
  /** Turn to this page, when something on it needs the person. A new object turns to it again. */
  goTo: { page: string } | null
}) {
  const [added, setAdded] = useState<string[]>([])
  const [page, setPage] = useState<string | null>(null)
  const [focus, setFocus] = useState<string | null>(null)
  // A field stays on its page while it is being emptied and retyped; an empty one is gone the next time the bill is opened.
  const [started] = useState(() => new Set(Object.keys(details)))
  const body = useRef<HTMLDivElement>(null)
  const groups = detailGroups(purchaseSide)
  const on = (f: DetailField) => !!details[f.key] || started.has(f.key) || added.includes(f.key)
  const pages = groups.flatMap((g) => {
    const fields = g.fields.filter(on)
    return Array.from({ length: Math.ceil(fields.length / FIELDS_PER_PAGE) }, (_, i) => ({
      name: i ? `${g.name} (${i + 1})` : g.name,
      fields: fields.slice(i * FIELDS_PER_PAGE, (i + 1) * FIELDS_PER_PAGE),
    }))
  })
  const names = [...pages.map((p) => p.name), BOOKS]
  const at = Math.max(0, names.indexOf(page ?? ''))
  const now = pages[at]

  useEffect(() => {
    if (goTo) setPage(goTo.page)
  }, [goTo])
  useEffect(() => {
    if (!focus) return
    body.current?.querySelector<HTMLElement>(`#detail-${focus}`)?.focus()
    setFocus(null)
  }, [focus])

  function add(key: string) {
    const group = groups.find((g) => g.fields.some((f) => f.key === key))
    if (!group) return
    const place = group.fields.filter((f) => on(f) || f.key === key).findIndex((f) => f.key === key)
    const n = Math.floor(place / FIELDS_PER_PAGE)
    setAdded([...added, key])
    setPage(n ? `${group.name} (${n + 1})` : group.name)
    setFocus(key)
  }

  return (
    <section aria-label="Details on this bill" className="min-w-0">
      <div className="mb-2 flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-heading">Details on this bill</h3>
        <AddMenu label="Add detail" groups={groups.map((g) => ({ name: g.name, options: g.fields.filter((f) => !on(f)) }))} onAdd={add} />
      </div>
      <div className="rounded-lg border bg-card p-3">
        <div role="tablist" aria-label="Pages of details" className="mb-3 flex flex-wrap gap-1 border-b pb-2">
          {names.map((name, i) => (
            <button
              key={name}
              type="button"
              role="tab"
              aria-selected={i === at}
              onClick={() => setPage(name)}
              className={cn('rounded-md px-2.5 py-1 text-[13px]', i === at ? 'bg-table-head font-medium text-table-head-foreground' : 'text-muted-foreground hover:bg-hover')}
            >
              {name}
            </button>
          ))}
        </div>
        <div ref={body} className="min-h-36">
          {now ? (
            <div className="grid gap-x-6 gap-y-1.5 @2xl:grid-cols-2">
              {now.fields.map((f) => (
                <div key={f.key} className="grid grid-cols-[7.5rem_minmax(0,1fr)] items-center gap-2">
                  <label htmlFor={`detail-${f.key}`} className="text-[13px] text-muted-foreground">{f.label}</label>
                  <DetailInput field={f} id={`detail-${f.key}`} value={details[f.key] ?? ''} invalid={!!errors[f.key]} onChange={(value) => onChange({ ...details, [f.key]: value })} />
                  {errors[f.key] && <p role="alert" className="col-span-2 text-xs text-destructive">{errors[f.key]}</p>}
                </div>
              ))}
            </div>
          ) : (
            books
          )}
        </div>
        <div className="mt-3 flex items-center justify-between gap-2 text-sm text-muted-foreground">
          <span className="num">Page {at + 1} of {names.length}</span>
          <div className="flex gap-1">
            <Button size="sm" variant="outline" disabled={at === 0} onClick={() => setPage(names[at - 1]!)}>
              <ChevronLeft /> Back
            </Button>
            <Button size="sm" variant="outline" disabled={at === names.length - 1} onClick={() => setPage(names[at + 1]!)}>
              Next <ChevronRight />
            </Button>
          </div>
        </div>
      </div>
    </section>
  )
}
