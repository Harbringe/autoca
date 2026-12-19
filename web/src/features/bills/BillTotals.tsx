// What the bill comes to, added up the way the paper does it: before GST, the taxes it carries, its charges, the rounding, the total.
// Only what applies to this bill has a line; the rest is under "Add charge or discount".

import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Money } from '@/components/ca/Money'
import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/controls'
import { Input } from '@/components/ui/input'
import { TDS_SECTIONS, type VoucherKind } from '@/lib/vouchers'
import { AddMenu } from './BillDetailsPanel'

export type TaxKey = 'cgst' | 'sgst' | 'igst' | 'cess'
export type ChargeKey = 'freight' | 'hamali' | 'insurance' | 'other' | 'tcs' | 'discount' | 'tds'

export const TAXES: [TaxKey, string][] = [['cgst', 'CGST'], ['sgst', 'SGST'], ['igst', 'IGST'], ['cess', 'Cess']]
const CHARGES: [ChargeKey, string, 'purchase' | 'any'][] = [
  ['freight', 'Freight / loading', 'purchase'],
  ['hamali', 'Hamali', 'purchase'],
  ['insurance', 'Insurance', 'purchase'],
  ['other', 'Other charges', 'purchase'],
  ['tcs', 'TCS', 'purchase'],
  ['discount', 'Discount', 'any'],
  ['tds', 'TDS deducted', 'purchase'],
]

function Line({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <div className="flex min-h-8 items-center justify-between gap-3">
      <span className="text-muted-foreground" title={hint}>{label}</span>
      {children}
    </div>
  )
}

export function BillTotals({
  kind,
  taxable,
  taxes,
  onTax,
  charges,
  onCharge,
  tdsSection,
  onTdsSection,
  rcm,
  roundOff,
  onRoundOff,
  onRoundToRupee,
  canRound,
  total,
  party,
  partyLabel,
  error,
}: {
  kind: VoucherKind
  taxable: number
  taxes: Record<TaxKey, string>
  onTax: (key: TaxKey, value: string) => void
  charges: Record<ChargeKey, string>
  onCharge: (key: ChargeKey, value: string) => void
  tdsSection: string
  onTdsSection: (value: string) => void
  rcm: boolean
  roundOff: string
  onRoundOff: (value: string) => void
  onRoundToRupee: () => void
  canRound: boolean
  /** The bill's own total, before anything is held back from the party. */
  total: number
  /** What goes to the party's account: the total less TDS, and less the GST under reverse charge. */
  party: number
  partyLabel: string
  error: string | null
}) {
  const [added, setAdded] = useState<string[]>([])
  const [focus, setFocus] = useState<string | null>(null)
  const box = useRef<HTMLElement>(null)
  useEffect(() => {
    if (!focus) return
    box.current?.querySelector<HTMLElement>(`[data-line="${focus}"]`)?.focus()
    setFocus(null)
  }, [focus])

  const anyTax = TAXES.some(([key]) => taxes[key].trim())
  // With no tax yet, the three GST boxes are there to type in; after that only the ones the bill has.
  const showTax = (key: TaxKey) => !!taxes[key].trim() || added.includes(key) || (!anyTax && key !== 'cess') || ((key === 'cgst' || key === 'sgst') && !!(taxes.cgst.trim() || taxes.sgst.trim()))
  const offered = CHARGES.filter(([, , where]) => where === 'any' || kind === 'PURCHASE')
  const showCharge = (key: ChargeKey) => !!charges[key].trim() || added.includes(key)
  const amount = (key: string, label: string, value: string, set: (value: string) => void) => (
    <Input data-line={key} aria-label={label} inputMode="decimal" className="h-8 w-32 text-right tabular-nums" value={value} onChange={(e) => set(e.target.value)} />
  )
  const charge = (key: ChargeKey) => offered.some(([k]) => k === key) && showCharge(key)

  return (
    <section ref={box} aria-label="What this comes to" className="grid content-start gap-0.5 text-sm">
      <h3 className="mb-1.5 text-sm font-semibold text-heading">Totals</h3>
      <Line label="Before GST"><Money paise={taxable} /></Line>
      {charge('discount') && (
        <Line label="Discount given" hint="For the record: the amounts above already have it taken off.">
          {amount('discount', 'Discount given', charges.discount, (v) => onCharge('discount', v))}
        </Line>
      )}
      {TAXES.filter(([key]) => showTax(key)).map(([key, label]) => (
        <Line key={key} label={label}>{amount(key, label, taxes[key], (v) => onTax(key, v))}</Line>
      ))}
      {offered.filter(([key]) => key !== 'discount' && key !== 'tds' && charge(key)).map(([key, label]) => (
        <Line key={key} label={label}>{amount(key, label, charges[key], (v) => onCharge(key, v))}</Line>
      ))}
      <Line label="Round off">
        <span className="flex items-center gap-1">
          <Button type="button" variant="ghost" size="sm" className="px-2 text-link" aria-label="Round to a whole rupee" title="Fill the round off that brings the total to a whole rupee" disabled={!canRound} onClick={onRoundToRupee}>
            Round
          </Button>
          <Input aria-label="Round off (₹, + or −)" inputMode="decimal" className="h-8 w-32 text-right tabular-nums" value={roundOff} onChange={(e) => onRoundOff(e.target.value)} />
        </span>
      </Line>
      <div className="mt-1 flex items-center justify-between gap-3 border-t pt-2 text-lg font-semibold text-heading">
        <span>Total</span>
        <Money paise={total} />
      </div>
      {charge('tds') && (
        <>
          <Line label="Less: TDS deducted">{amount('tds', 'TDS deducted', charges.tds, (v) => onCharge('tds', v))}</Line>
          <Line label="TDS section">
            <Select aria-label="TDS section" className="h-8 w-44" value={tdsSection} onChange={(e) => onTdsSection(e.target.value)}>
              <option value="">None</option>
              {TDS_SECTIONS.map(([code, label]) => (
                <option key={code} value={code}>{label}</option>
              ))}
            </Select>
          </Line>
        </>
      )}
      {error ? (
        <p role="status" className="mt-1 text-warning">{error}</p>
      ) : (
        party !== total && (
          <Line label={`${partyLabel} is owed${rcm ? ' (GST is ours to pay)' : ''}`}><Money paise={party} className="font-medium" /></Line>
        )
      )}
      <div className="-ml-2">
        <AddMenu
          label="Add charge or discount"
          groups={[
            { name: 'Charges', options: offered.filter(([key]) => !showCharge(key)).map(([key, label]) => ({ key, label })) },
            { name: 'Tax', options: TAXES.filter(([key]) => !showTax(key)).map(([key, label]) => ({ key, label })) },
          ]}
          onAdd={(key) => {
            setAdded([...added, key])
            setFocus(key)
          }}
        />
      </div>
    </section>
  )
}
