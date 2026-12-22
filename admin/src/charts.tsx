// The few chart shapes the costs need. Colour names what a cost is for and never changes with rank or filter; every chart
// says its figures to a pointer, to the keyboard and to a screen reader, and has the same figures in a table on its page.

import { useState, type CSSProperties, type ReactNode } from 'react'
import { dollars, rupees, shortRupees } from './words'

export interface Part {
  key: string
  name: string
  color: string
  paise: number
  /** The same amount in US cents, where the bill has one. */
  cents?: number
}
const paint = (color: string) => ({ '--c': color }) as CSSProperties
const total = (parts: Part[]) => parts.reduce((n, p) => n + p.paise, 0)
export const share = (part: number, whole: number) => (whole ? `${((part / whole) * 100).toFixed(1)}%` : '—')

/** The top of the scale: the next round figure, so the middle line is round too. */
export function ceiling(most: number): number {
  if (most <= 0) return 100
  const unit = 10 ** Math.floor(Math.log10(most))
  return [1, 2, 4, 6, 8, 10].map((n) => n * unit).find((n) => n >= most)!
}

export const Legend = ({ of }: { of: Pick<Part, 'key' | 'name' | 'color'>[] }) => (
  <div className="legend">
    {of.map((p) => (
      <span key={p.key}>
        <i className="key" style={paint(p.color)} />
        {p.name}
      </span>
    ))}
  </div>
)

export interface Group {
  key: string
  /** Under the column, and in full where there is room for it. */
  short: string
  long: string
  parts: Part[]
}

/** A column for each month: one pile of parts, or the parts side by side. Every part of a pile is above zero. */
export function Columns({ name, groups, side, empty }: { name: string; groups: Group[]; side?: boolean; empty: string }) {
  const [at, setAt] = useState<string | null>(null)
  const shown = groups.map((g) => ({ ...g, parts: side ? g.parts : g.parts.filter((p) => p.paise > 0) }))
  const most = Math.max(0, ...shown.map((g) => (side ? Math.max(...g.parts.map((p) => p.paise)) : total(g.parts))))
  if (most <= 0) return <p className="muted">{empty}</p>
  const top = ceiling(most)
  const high = (paise: number) => ({ height: `${(Math.max(paise, 0) / top) * 100}%` })
  const present = groups[0]!.parts.filter((p) => side || groups.some((g) => g.parts.some((q) => q.key === p.key && q.paise > 0)))
  return (
    <>
      <Legend of={present} />
      <div className="plot">
        <div className="scale tall" aria-hidden="true">
          <span>{shortRupees(top)}</span>
          <span>{shortRupees(top / 2)}</span>
          <span>₹0</span>
        </div>
        <div className="cols" role="group" aria-label={name}>
          {shown.map((g, i) => {
            const words = side ? g.parts.map((p) => `${p.name} ${rupees(p.paise)}`).join(', ') : rupees(total(g.parts))
            return (
              <button key={g.key} aria-label={`${g.long}: ${words}`} onMouseEnter={() => setAt(g.key)} onFocus={() => setAt(g.key)} onMouseLeave={() => setAt(null)} onBlur={() => setAt(null)}>
                {side ? (
                  g.parts.map((p) => <i key={p.key} className="one" style={{ ...paint(p.color), ...high(p.paise) }} />)
                ) : (
                  <span className="pile">
                    {g.parts.map((p) => (
                      <i key={p.key} style={{ ...paint(p.color), ...high(p.paise) }} />
                    ))}
                  </span>
                )}
                {at === g.key && (
                  <span className="tip" style={i < shown.length / 2 ? { left: 0 } : { right: 0 }}>
                    <span className="wide" style={{ color: 'var(--ink)' }}>{g.long}</span>
                    {g.parts.map((p) => (
                      <TipRow key={p.key} part={p} />
                    ))}
                    {!side && g.parts.length !== 1 && <TipRow part={{ key: '', name: 'Total', color: 'transparent', paise: total(g.parts) }} />}
                  </span>
                )}
              </button>
            )
          })}
        </div>
        <div className="names" aria-hidden="true">
          {groups.map((g) => (
            <span key={g.key}>{g.short}</span>
          ))}
        </div>
      </div>
    </>
  )
}

const TipRow = ({ part }: { part: Part }) => (
  <>
    <i className="dash" style={{ ...paint(part.color), minHeight: 0 }} />
    <span>{part.name}</span>
    <b>{rupees(part.paise)}</b>
  </>
)

/** What a whole is made of: one bar, and under it every part with its figure, closed off by the total. */
/** The same amount in dollars, small, under the rupees. */
const Usd = ({ parts }: { parts: Part[] }) => (parts.some((p) => p.cents !== undefined) ? <span className="usd">{dollars(parts.reduce((n, p) => n + (p.cents ?? 0), 0))}</span> : null)

export function Split({ parts, empty }: { parts: Part[]; empty: string }) {
  const some = parts.filter((p) => p.paise > 0)
  const all = total(parts)
  if (!some.length) return <p className="muted">{empty}</p>
  return (
    <>
      <div className="split" aria-hidden="true">
        {some.map((p) => (
          <i key={p.key} title={`${p.name}: ${rupees(p.paise)}`} style={{ ...paint(p.color), flexGrow: p.paise }} />
        ))}
      </div>
      <ul className="parts">
        {[...parts].filter((p) => p.paise).sort((a, b) => b.paise - a.paise).map((p) => (
          <li key={p.key}>
            <i className="key" style={paint(p.color)} />
            <span>{p.name}</span>
            <b>{rupees(p.paise)}<Usd parts={[p]} /></b>
            <small>{share(p.paise, all)}</small>
          </li>
        ))}
        <li className="last">
          <i />
          <span>Total</span>
          <b>{rupees(all)}<Usd parts={parts} /></b>
          <small />
        </li>
      </ul>
    </>
  )
}

/** Who cost the most, longest bar first, each bar made of what it was for. */
export function Ranks({ rows, limit = 8 }: { rows: { key: string; name: string; parts: Part[]; open?: () => void }[]; limit?: number }) {
  const order = rows.filter((r) => total(r.parts) > 0).sort((a, b) => total(b.parts) - total(a.parts))
  const shown: { key: string; name: string; parts: Part[]; open?: () => void }[] = order.slice(0, limit)
  const rest = order.slice(limit)
  if (rest.length) shown.push({ key: 'rest', name: `${rest.length} more`, parts: shown[0]!.parts.map((p, i) => ({ ...p, paise: rest.reduce((n, r) => n + r.parts[i]!.paise, 0), cents: rest.reduce((n, r) => n + (r.parts[i]!.cents ?? 0), 0) })) })
  if (!shown.length) return null
  const most = Math.max(...shown.map((r) => total(r.parts)))
  const present = shown[0]!.parts.filter((_p, i) => shown.some((r) => r.parts[i]!.paise > 0))
  return (
    <>
      <Legend of={present} />
      <div className="ranks">
        {shown.map((r): ReactNode => [
          r.open ? <button key={r.key} className="link" title={r.name} onClick={r.open}>{r.name}</button> : <span key={r.key}>{r.name}</span>,
          <div key={`${r.key}:`} className="rank">
            <div className={total(r.parts) / most < 0.15 ? 'split thin' : 'split'} style={{ width: `calc((100% - 92px) * ${total(r.parts) / most})` }}>
              {r.parts.filter((p) => p.paise > 0).map((p) => (
                <i key={p.key} title={`${p.name}: ${rupees(p.paise)}`} style={{ ...paint(p.color), flexGrow: p.paise }} />
              ))}
            </div>
            <b>{rupees(total(r.parts))}<Usd parts={r.parts} /></b>
          </div>,
        ])}
      </div>
    </>
  )
}
