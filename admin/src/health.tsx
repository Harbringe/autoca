import { get } from './api'
import { Panel, Problem, Tag, useLoad } from './ui'
import { count } from './usage'
import type { Tone } from './words'

export interface Health {
  state: 'good' | 'watch' | 'risk' | 'off'
  reasons: string[]
  steps: { name: string; done: boolean }[]
  changes: number
  changes_before: number | null
}
export const HEALTH: Record<Health['state'], [string, Tone]> = { good: ['Doing well', 'good'], watch: ['Watch', 'warn'], risk: ['At risk', 'bad'], off: ['Disabled', 'plain'] }
export const useHealth = () => useLoad(() => get<{ firms: Record<string, Health> }>('/admin-api/health'), 'health')

export function FirmHealth({ id }: { id: string }) {
  const { data, error } = useHealth()
  const h = data?.firms[id]
  if (!h) return <Problem message={error} />
  return (
    <Panel title="How it is doing" side={<Tag tone={HEALTH[h.state][1]}>{HEALTH[h.state][0]}</Tag>}>
      {h.reasons.length > 0 && (
        <ul style={{ margin: 0, paddingLeft: 18 }}>
          {h.reasons.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      )}
      <ul className="steps">
        {h.steps.map((s) => (
          <li key={s.name} className={s.done ? 'done' : 'muted'}>
            {s.name}
            {!s.done && ' (not yet)'}
          </li>
        ))}
      </ul>
      <p className="muted">
        {count(h.changes)} uploads and changes in the last 28 days{h.changes_before === null ? '. There is no earlier period to compare with yet.' : `, against ${count(h.changes_before)} in the 28 before.`}
      </p>
    </Panel>
  )
}
