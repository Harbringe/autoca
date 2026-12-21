// What the bill comes to, added up the way the paper does it: before GST, the taxes it carries, its charges, the rounding, the total.
// Only what applies to this bill has a line; the rest is under "Add charge or discount".

import { Plus } from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Money } from '@/components/ca/Money'
import { Button } from '@/components/ui/button'
import { Select } from '@/components/ui/controls'
import { Input } from '@/components/ui/input'
import { formatPaise } from '@/lib/format'
import { TDS_RATES, TDS_SECTIONS, tdsOn, type VoucherKind } from '@/lib/vouchers'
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
  tdsRate,
  onTdsRate,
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
  /** The rate the amount is being worked out at; null when it was typed. */
  tdsRate: number | null
  onTdsRate: (value: number) => void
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
  const canTds = kind === 'PURCHASE' || kind === 'SALES'
  const showTds = canTds && (added.includes('tds') || !!tdsSection || !!charges.tds.trim())
  const rates = TDS_RATES[tdsSection] ?? []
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
      {offered.filter(([key]) => key !== 'discount' && charge(key)).map(([key, label]) => (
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
      {showTds && (
        <>
          <Line label="TDS section">
            <Select data-line="tds" aria-label="TDS section" className="h-8 w-44" value={tdsSection} onChange={(e) => onTdsSection(e.target.value)}>
              <option value="">{kind === 'SALES' ? 'No TDS' : 'Choose…'}</option>
              {TDS_SECTIONS.filter(([code]) => kind === 'PURCHASE' || TDS_RATES[code]).map(([code, label]) => (
                <option key={code} value={code}>{label}</option>
              ))}
            </Select>
          </Line>
          {kind === 'PURCHASE' && (
            <>
              {rates.length > 0 && taxable > 0 && (
                <Line label="Work it out at">
                  <span className="flex gap-1">
                    {rates.map((rate) => (
                      <Button key={rate} type="button" size="sm" variant="outline" aria-pressed={tdsRate === rate} className="h-7 px-2 aria-pressed:bg-accent" onClick={() => onTdsRate(rate)}>{rate}%</Button>
                    ))}
                  </span>
                </Line>
              )}
              <Line label="Less: TDS deducted">{amount('tds', 'TDS deducted', charges.tds, (v) => onCharge('tds', v))}</Line>
              {tdsSection && !charges.tds.trim() && <p className="text-xs text-muted-foreground">Nothing is deducted until there is an amount.</p>}
              {tdsSection === '194Q' && <p className="text-xs text-muted-foreground">194Q is only on purchases above ₹50 lakh in the year from one supplier.</p>}
            </>
          )}
          {kind === 'SALES' && tdsSection && taxable > 0 && (
            <div className="grid gap-1" role="group" aria-label="TDS the customer deducts">
              {rates.map((rate) => (
                <Line key={rate} label={`At ${rate}%: less ${formatPaise(tdsOn(taxable, rate))}`}>
                  <Money paise={total - tdsOn(taxable, rate)} className="font-medium" />
                </Line>
              ))}
              <p className="text-xs text-muted-foreground">
                What you should receive. The full bill is booked now; the TDS goes to TDS Receivable when the payment arrives less the tax. Kept for this customer’s later bills too.
              </p>
            </div>
          )}
        </>
      )}
      {error ? (
        <p role="status" className="mt-1 text-warning">{error}</p>
      ) : (
        party !== total && (
          <Line label={`${partyLabel} is owed${rcm ? ' (GST is ours to pay)' : ''}`}><Money paise={party} className="font-medium" /></Line>
        )
      )}
      <div className="-ml-2 flex flex-wrap">
        {canTds && !showTds && (
          <Button type="button" size="sm" variant="ghost" className="text-link" onClick={() => { setAdded([...added, 'tds']); setFocus('tds') }}>
            <Plus /> Add TDS
          </Button>
        )}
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
