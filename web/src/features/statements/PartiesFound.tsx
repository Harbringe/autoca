// Parties found in this client's statements: who the money moved to and from, for a person to tick the real ones.
//
// A statement names everyone, and most are not suppliers or customers: one-off payees, the client's own people. So nothing
// becomes a party on its own. The people who recur are listed with how often and how much, a role is suggested from the
// direction of the money, and ticking one makes the party and attaches its rows. Their own ledger is opened on first use.

import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { toast } from '@/lib/toast'
import { messageOf } from '@/api/errors'
import { partyCandidates, useCreateFoundParties } from '@/api/queries/bills'
import { GridTable } from '@/components/ca/GridTable'
import { Button } from '@/components/ui/button'
import { Checkbox, Select } from '@/components/ui/controls'
import { formatDate, plural } from '@/lib/format'
import { useSession } from '@/session/session'

const ROLES = [
  ['VENDOR', 'Supplier'],
  ['CUSTOMER', 'Customer'],
  ['BOTH', 'Both'],
  ['OTHER', 'Other'],
] as const

export function PartiesFound({ clientId }: { clientId: string }) {
  const { can } = useSession()
  const [oneOffs, setOneOffs] = useState(false)
  const list = useQuery(partyCandidates(clientId, oneOffs))
  const create = useCreateFoundParties(clientId)
  const [ticked, setTicked] = useState<Record<string, boolean>>({})
  const [roles, setRoles] = useState<Record<string, string>>({})
  const mayCreate = can('party.manage')

  if (!list.data) return null
  const items = list.data.candidates
  if (items.length === 0 && !oneOffs) return null
  const chosen = items.filter((c) => ticked[c.name])

  async function make() {
    try {
      const made = await create.mutateAsync(chosen.map((c) => ({ name: c.name, role: roles[c.name] ?? c.suggested_role })))
      toast.success(`${plural(made.created, 'party', 'parties')} created`)
      setTicked({})
    } catch (e) {
      toast.error(messageOf(e))
    }
  }

  return (
    <section className="grid gap-2" aria-labelledby="st-parties">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="st-parties" className="text-[15px] font-semibold text-heading">
          Parties found in these statements
        </h2>
        <Checkbox label="Include people seen only once" className="text-muted-foreground" checked={oneOffs} onChange={(e) => setOneOffs(e.target.checked)} />
      </div>
      <p className="text-sm text-muted-foreground">
        Tick the ones that are real suppliers or customers. Their rows are attached to them and later statements recognise them. Nothing is created until you do.
      </p>
      <GridTable
        id="parties-found"
        section="parties"
        caption="Parties found"
        rows={items}
        resetKey={`${oneOffs}`}
        rowKey={(c) => c.name}
        toolbar={(matching) =>
          mayCreate && matching.length > 1 ? (
            <div className="flex flex-wrap items-center gap-3 text-sm">
              <Checkbox
                label={`Select all ${matching.length}`}
                checked={matching.every((c) => ticked[c.name])}
                onChange={(e) => setTicked(e.target.checked ? Object.fromEntries(matching.map((c) => [c.name, true])) : {})}
              />
              <span className="text-muted-foreground" aria-live="polite">{chosen.length ? `${chosen.length} selected` : 'Nothing selected yet'}</span>
            </div>
          ) : null
        }
        columns={[
          {
            key: 'name',
            header: 'Name',
            optional: false,
            className: 'w-full',
            value: (c) => c.name,
            cell: (c) => (
              <span className="flex items-center gap-3">
                <Checkbox
                  checked={!!ticked[c.name]}
                  disabled={!mayCreate}
                  onChange={(e) => setTicked({ ...ticked, [c.name]: e.target.checked })}
                  aria-label={`Create ${c.name}`}
                />
                <span className="font-medium">{c.name}</span>
              </span>
            ),
          },
          { key: 'rows', header: 'Rows', align: 'right', priority: 2, value: (c) => c.count },
          { key: 'first', header: 'From', priority: 3, className: 'whitespace-nowrap', value: (c) => c.first, text: (c) => formatDate(c.first) },
          { key: 'last', header: 'To', priority: 3, className: 'whitespace-nowrap', value: (c) => c.last, text: (c) => formatDate(c.last) },
          { key: 'paid', header: 'Paid', align: 'right', priority: 2, value: (c) => c.paid_paise || null, text: (c) => (c.paid_paise ? c.paid_display : '') },
          { key: 'received', header: 'Received', align: 'right', priority: 2, value: (c) => c.received_paise || null, text: (c) => (c.received_paise ? c.received_display : '') },
          {
            key: 'role',
            header: 'Role',
            optional: false,
            cell: (c) => (
              <Select
                aria-label={`Role of ${c.name}`}
                className="h-8 w-32"
                disabled={!mayCreate}
                value={roles[c.name] ?? c.suggested_role}
                onChange={(e) => setRoles({ ...roles, [c.name]: e.target.value })}
              >
                {ROLES.map(([value, label]) => (
                  <option key={value} value={value}>{label}</option>
                ))}
              </Select>
            ),
          },
        ]}
      />
      {mayCreate && (
        <div className="flex justify-end">
          <Button disabled={chosen.length === 0 || create.isPending} onClick={() => void make()}>
            {create.isPending ? 'Creating…' : `Create ${plural(chosen.length, 'party', 'parties')}`}
          </Button>
        </div>
      )}
    </section>
  )
}
