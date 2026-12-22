// The server's codes, in the words the owner reads.

export const ROLE_NAMES: Record<string, string> = { OWNER: 'Owner', FIRM_ADMIN: 'Firm administrator', SENIOR_CA: 'Senior CA', STAFF: 'Staff', READ_ONLY: 'Read only' }

export const JOB_STATES: Record<string, [string, Tone]> = {
  PENDING: ['Waiting', 'warn'],
  RUNNING: ['Running', 'info'],
  SUCCEEDED: ['Finished', 'good'],
  FAILED: ['Failed', 'bad'],
}
export type Tone = 'good' | 'warn' | 'bad' | 'info' | 'plain'

const ACTIONS: Record<string, string> = {
  'firm.create': 'Created the firm',
  'firm.enable': 'Enabled the firm',
  'firm.disable': 'Disabled the firm',
  'firm.rename': 'Renamed the firm',
  'firm.limits': 'Changed the limits',
  'firm.access': 'Changed what the firm can do',
  'firm.sessions': 'Ended everyone’s sessions',
  'firm.note': 'Changed the private note',
  'member.invite': 'Invited a person',
  'member.role': 'Changed a role',
  'member.disable': 'Disabled a person',
  'member.enable': 'Enabled a person',
  'member.remove': 'Removed a person',
  'member.make-owner': 'Made a person the owner',
  'invite.reissue': 'Made a new invitation link',
  'invite.revoke': 'Cancelled an invitation',
  'user.reset_password': 'Made a password reset link',
  'user.reset_two_step': 'Reset two-step sign-in',
  'notice.create': 'Showed an announcement',
  'notice.end': 'Ended an announcement',
  'plan.save': 'Saved a plan version',
  'subscription.set': 'Changed a subscription',
  'invoice.issue': 'Issued an invoice',
  'invoice.credit': 'Issued a credit note',
  'payment.record': 'Recorded a payment',
  'payment.reverse': 'Reversed a payment',
  'billing.settings': 'Changed the business details',
  'cost.add': 'Entered a bill',
  'cost.reverse': 'Reversed a bill',
  'cost.aws': 'Read the AWS bill',
  'alert.dismiss': 'Put an alert away',
  'firm.log': 'Added to the support log',
  'firm.log_settled': 'Settled a problem',
  'firm.export': 'Exported the firm’s data',
  'agent.add': 'Added a support person',
  'agent.enable': 'Turned on a support person’s access',
  'agent.disable': 'Turned off a support person’s access',
  'agent.password': 'Made a support person’s password link',
  'agent.two_step': 'Reset a support person’s two-step sign-in',
}

/** ``import_tally_file`` and ``classify.run`` to "Import tally file" and "Classify run", for codes nobody has named. */
export const plain = (code: string) => {
  const spaced = code.replace(/[._-]+/g, ' ').trim()
  return spaced.charAt(0).toUpperCase() + spaced.slice(1).toLowerCase()
}
export const actionName = (code: string) => ACTIONS[code] ?? plain(code)
export const roleName = (code: string) => ROLE_NAMES[code] ?? plain(code)

const FIELDS: Record<string, string> = { is_active: 'active', max_members: 'people allowed', max_clients: 'clients allowed', trial_ends_on: 'trial ends', owner_email: 'owner', sessions_ended: 'sessions ended', role: 'role', name: 'name', message: 'message' }
const shown = (v: unknown): string => (v === null || v === undefined || v === '' ? 'none' : v === true ? 'yes' : v === false ? 'no' : typeof v === 'string' ? (ROLE_NAMES[v] ?? v) : typeof v === 'object' ? JSON.stringify(v) : String(v))

/** What a recorded action changed: only the fields that differ, old value first. */
export function difference(before: Record<string, unknown>, after: Record<string, unknown>): string {
  return Object.keys({ ...before, ...after })
    .filter((k) => k in after && shown(before[k]) !== shown(after[k]))
    .map((k) => `${FIELDS[k] ?? plain(k).toLowerCase()}: ${k in before ? `${shown(before[k])} to ` : ''}${shown(after[k])}`)
    .join('; ')
}

const at = (iso: string) => new Date(iso)
export const when = (iso: string | null) => (iso ? at(iso).toLocaleString('en-IN', { day: 'numeric', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit' }) : '—')
export const day = (iso: string | null) => (iso ? new Date(iso.length === 10 ? `${iso}T00:00:00` : iso).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' }) : '—')

/** For an axis, where there is no room for paise. */
export const shortRupees = (paise: number) => {
  const n = Math.abs(paise) / 100
  const cut = (v: number, unit: string) => `₹${Number(v.toFixed(v < 10 ? 1 : 0))}${unit}`
  return `${paise < 0 ? '−' : ''}${n >= 1e7 ? cut(n / 1e7, ' Cr') : n >= 1e5 ? cut(n / 1e5, ' L') : n >= 1000 ? cut(n / 1000, 'k') : cut(n, '')}`
}
/** US cents to dollars. A cost under a cent says so instead of $0.00. */
export const dollars = (cents: number) => (cents !== 0 && Math.abs(cents) < 1 ? 'under $0.01' : `${cents < 0 ? '−' : ''}$${(Math.abs(cents) / 100).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`)
/** Paise to rupees, with Indian grouping. Two decimals always, so a column lines up. */
export const rupees = (paise: number) => `${paise < 0 ? '−' : ''}₹${(Math.abs(paise) / 100).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
