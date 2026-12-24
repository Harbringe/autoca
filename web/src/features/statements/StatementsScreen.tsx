// The client's bank accounts and every statement on file.
//
// Upload is at the top because it is the first thing done here. Below it, each account with
// the balance it opened at, and each statement with its period and totals, which are the
// figures a CA ties to the bank's own document. From a statement: look at its rows, export it
// to Tally, or take it back out if it was the wrong file.

import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { FileUp, GitMerge, Pencil, Trash2 } from 'lucide-react'
import { useMemo, useState } from 'react'
import { toast } from '@/lib/toast'
import { raw } from '@/api/client'
import { messageOf } from '@/api/errors'
import { reviewQueue, statementRowsPage } from '@/api/queries/books'
import { bankAccounts, reviewSummary, statements, useInvalidateClient, V1 } from '@/api/queries/clients'
import type { BankAccount, Statement } from '@/api/types'
import { Confirm } from '@/components/ca/Confirm'
import { Money } from '@/components/ca/Money'
import { EmptyState, ErrorState } from '@/components/ca/Page'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { StandingBar } from '@/components/ca/StandingBar'
import { GridTable, type GridColumn } from '@/components/ca/GridTable'
import { AssistantStrip } from '@/features/assistant/AssistantStrip'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Field } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/controls'
import { Spinner } from '@/components/ui/spinner'
import { formatDate, formatPaise, plural } from '@/lib/format'
import { useSession } from '@/session/session'
import { MissingPeriods } from './MissingPeriods'
import { PartiesFound } from './PartiesFound'
import { groupByAccount, rowsHeadline } from './statementGroups'
import { usePageSize } from '@/lib/pageSizes'
import { OpeningBalance, useUpload } from './UploadDialog'
import { reviewStage, waitingByStatement, waitingWords } from './statementReview'

/** The Rows and Delete buttons at the end of a statement row. */
const ROW_BUTTON = 'h-8 rounded-md px-3 font-semibold max-sm:h-11 text-heading dark:border-border-strong dark:bg-background dark:hover:bg-hover'

export function StatementsScreen({ clientId }: { clientId: string }) {
  const { can } = useSession()
  const upload = useUpload()
  const accounts = useQuery(bankAccounts(clientId))
  const stmts = useQuery(statements(clientId))
  const [opening, setOpening] = useState<BankAccount | null>(null)
  const [renaming, setRenaming] = useState<BankAccount | null>(null)
  const [tidying, setTidying] = useState<{ account: BankAccount; mode: 'remove' | 'merge' } | null>(null)
  const [viewing, setViewing] = useState<Statement | null>(null)
  const [removing, setRemoving] = useState<Statement | null>(null)
  const invalidate = useInvalidateClient(clientId)

  const summary = useQuery({ ...reviewSummary(clientId), enabled: can('transaction.view') })
  // What is waiting in each statement, so each can be reviewed on its own. The same two lists the Review screen reads.
  const needsQueue = useQuery({ ...reviewQueue(clientId, 'unresolved'), enabled: can('transaction.view') })
  const readyQueue = useQuery({ ...reviewQueue(clientId, 'pending_approval'), enabled: can('transaction.view') })
  const waitingBy = useMemo(() => waitingByStatement(needsQueue.data ?? [], readyQueue.data ?? []), [needsQueue.data, readyQueue.data])
  const waitingKnown = !!needsQueue.data && !!readyQueue.data
  const rowsOnFile = (stmts.data?.results ?? []).reduce((n, s) => n + (s.rows_held ?? s.transaction_count), 0)
  // Rows waiting are the review queue; whatever else is on file has been posted.
  const waiting = summary.data ? summary.data.unresolved + summary.data.pending_approval : 0
  const standing = summary.data ? { posted: Math.max(0, rowsOnFile - waiting), ready: summary.data.pending_approval, needs: summary.data.unresolved } : null

  const { groups, orphans } = groupByAccount(accounts.data?.results ?? [], stmts.data?.results ?? [])

  const statementColumns: GridColumn<Statement>[] = [
    {
      key: 'period',
      header: 'Period',
      optional: false,
      value: (s) => s.period_end,
      text: (s) => `${formatDate(s.period_start)} to ${formatDate(s.period_end)} ${s.document.original_filename}`,
      cell: (s) => (
        <>
          <span className="num">
            {formatDate(s.period_start)} to {formatDate(s.period_end)}
          </span>
          <div className="max-w-56 truncate text-xs text-muted-foreground" title={s.document.original_filename}>
            {s.document.original_filename}
          </div>
        </>
      ),
    },
    { key: 'rows', header: 'Rows', align: 'right', priority: 2, value: (s) => s.transaction_count,
      cell: (s) => (
        <>
          {s.transaction_count}
          {s.rows_held != null && s.rows_held < s.transaction_count && (
            <div className="text-xs text-muted-foreground" title="The other rows are on a statement uploaded before this one, and are counted once">
              {s.rows_held} new
            </div>
          )}
        </>
      ),
    },
    {
      key: 'waiting',
      header: 'To review',
      text: (s) => (waitingKnown ? (waitingWords(waitingBy.get(s.id)) ?? 'All posted') : ''),
      cell: (s) => {
        if (!can('transaction.view')) return null
        if (!waitingKnown) return <span className="text-faint" aria-hidden>…</span>
        const words = waitingWords(waitingBy.get(s.id))
        return words ? <span className="text-sm">{words}</span> : <span className="text-sm text-muted-foreground">All posted</span>
      },
    },
    { key: 'opening', header: 'Opening', align: 'right', priority: 3, value: (s) => s.opening_balance_paise, text: (s) => formatPaise(s.opening_balance_paise, { symbol: false }), cell: (s) => <span className="font-mono"><Money display={s.opening_balance_display} /></span> },
    { key: 'withdrawals', header: 'Withdrawals', align: 'right', value: (s) => s.total_debit_paise, text: (s) => formatPaise(s.total_debit_paise, { symbol: false }), cell: (s) => <span className="font-mono"><Money display={s.total_debit_display} /></span> },
    { key: 'deposits', header: 'Deposits', align: 'right', value: (s) => s.total_credit_paise, text: (s) => formatPaise(s.total_credit_paise, { symbol: false }), cell: (s) => <span className="font-mono"><Money display={s.total_credit_display} /></span> },
    { key: 'closing', header: 'Closing', align: 'right', priority: 3, value: (s) => s.closing_balance_paise, text: (s) => formatPaise(s.closing_balance_paise, { symbol: false }), cell: (s) => <span className="font-mono font-semibold text-heading"><Money display={s.closing_balance_display} /></span> },
  ]
  const statementActions = (s: Statement) => (
        <span className="flex justify-end gap-1">
          {can('transaction.view') &&
            (waitingKnown && !waitingWords(waitingBy.get(s.id)) ? (
              <Button variant="outline" className={ROW_BUTTON} disabled title="Everything in this statement is posted">
                Review
              </Button>
            ) : (
              <Button asChild variant={waitingKnown ? 'primary' : 'outline'} className={ROW_BUTTON}>
                <Link
                  to="/clients/$clientId/review"
                  params={{ clientId }}
                  // Until what is waiting is known the stage is left to Review, which opens where the work is.
                  search={{ stage: waitingKnown ? reviewStage(waitingBy.get(s.id)) : undefined, statement: s.id }}
                  aria-label={`Review the statement ${formatDate(s.period_start)} to ${formatDate(s.period_end)}`}
                >
                  Review
                </Link>
              </Button>
            ))}
          <Button variant="outline" className={ROW_BUTTON} onClick={() => setViewing(s)} aria-label={`Rows of the statement ${formatDate(s.period_start)} to ${formatDate(s.period_end)}`}>
            Rows
          </Button>
          {can('statement.delete') && (
            <Button variant="outline" className={ROW_BUTTON} onClick={() => setRemoving(s)} aria-label={`Remove the statement ${formatDate(s.period_start)} to ${formatDate(s.period_end)}`}>
              Delete
            </Button>
          )}
        </span>
  )

  return (
    <div className="grid gap-5">
      {(standing || can('transaction.view')) && (
        <section aria-labelledby="st-standing" className="grid gap-4 rounded-xl border border-border-strong bg-surface-2 p-6">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
            <h2 id="st-standing" className="text-xl font-semibold text-heading">
              {standing ? rowsHeadline(rowsOnFile, waiting) : 'Where the rows stand'}
            </h2>
            {standing && <span className="text-sm text-muted-foreground">From {plural(stmts.data?.results.length ?? 0, 'statement')}</span>}
          </div>
          {standing ? (
            <StandingBar {...standing} roomy />
          ) : summary.error ? (
            <ErrorState error={summary.error} retry={() => void summary.refetch()} />
          ) : (
            <div className="skeleton h-8 w-full" aria-hidden />
          )}
          <AssistantStrip clientId={clientId} />
        </section>
      )}

      {accounts.error ? (
        <ErrorState error={accounts.error} retry={() => void accounts.refetch()} />
      ) : stmts.error ? (
        <ErrorState error={stmts.error} retry={() => void stmts.refetch()} />
      ) : accounts.isPending || stmts.isPending ? (
        <Spinner label="Loading bank accounts and statements…" />
      ) : (accounts.data?.results.length ?? 0) === 0 && (stmts.data?.results.length ?? 0) === 0 ? (
        <EmptyState
          title="No statements yet"
          action={
            can('document.upload') && (
              <Button onClick={upload.open}>
                <FileUp /> Upload bank statement
              </Button>
            )
          }
        >
          Upload the PDF from net banking, any bank. Everything in the books starts from a bank statement. An account is set up from the first statement uploaded for it.
        </EmptyState>
      ) : (
        <div className="grid gap-5">
          {groups.map(({ account: a, statements: list }) => (
            <section key={a.id} aria-labelledby={`st-acct-${a.id}`} className="grid gap-4 rounded-xl border border-border-strong bg-surface-2 p-6">
              <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
                <div className="min-w-0">
                  <h2 id={`st-acct-${a.id}`} className="text-[22px] font-semibold leading-tight text-heading">
                    {a.label}
                  </h2>
                  <p className="mt-0.5 text-[13px] text-muted-foreground">
                    {a.ifsc && <span className="num">{a.ifsc} · </span>}Ledger in Tally: {a.ledger_name}
                  </p>
                </div>
                <div className="grid gap-1 sm:justify-items-end">
                  <div className="sm:text-right">
                    <p className="text-xs text-muted-foreground">
                      Opening balance{a.has_opening_balance ? ` as at ${formatDate(a.opening_as_of)}` : ''}
                    </p>
                    <p className="font-mono text-3xl font-semibold text-heading">
                      {a.has_opening_balance ? <Money display={a.opening_balance_display} /> : <Badge tone="attention">Not known yet</Badge>}
                    </p>
                  </div>
                  {a.opening_basis && (
                    <p className="text-xs text-muted-foreground">{a.opening_basis === 'TALLY' ? 'Filled in from Tally' : 'Filled in from the first statement'}. Not yet confirmed.</p>
                  )}
                  {can('ledger.manage') && (
                    <span className="flex gap-1">
                      <Button size="sm" variant={a.has_opening_balance ? 'link' : 'primary'} className={a.has_opening_balance ? 'h-auto px-0 font-semibold underline' : undefined} onClick={() => setOpening(a)}>
                        {a.opening_basis ? 'Check and confirm' : a.has_opening_balance ? 'Change opening' : 'Confirm opening'}
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => setRenaming(a)} aria-label={`Rename ledger for ${a.label}`}>
                        <Pencil />
                      </Button>
                      {(accounts.data?.results.length ?? 0) > 1 && (
                        <Button size="sm" variant="ghost" onClick={() => setTidying({ account: a, mode: 'merge' })} aria-label={`Merge ${a.label} into another account`} title="Merge into another account">
                          <GitMerge />
                        </Button>
                      )}
                      {list.length === 0 && (
                        <Button size="sm" variant="ghost" onClick={() => setTidying({ account: a, mode: 'remove' })} aria-label={`Remove ${a.label}`} title="Remove this account">
                          <Trash2 />
                        </Button>
                      )}
                    </span>
                  )}
                </div>
              </div>
              {a.has_opening_balance && a.opening_to_confirm && (
                <div role="status" className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-accent-edge bg-accent px-4 py-3 text-sm">
                  <p className="min-w-0 flex-1">
                    <b className="font-semibold">Earlier statements are on file and lead up to the opening balance.</b> The books can now start from{' '}
                    {formatDate(a.opening_to_confirm.as_of)} at {a.opening_to_confirm.balance_display}. Rows from before{' '}
                    {formatDate(a.opening_as_of)} cannot be posted until you confirm this.
                  </p>
                  {can('ledger.manage') && (
                    <Button size="sm" onClick={() => setOpening(a)}>
                      Move the opening balance
                    </Button>
                  )}
                </div>
              )}
              <MissingPeriods gaps={a.missing_periods ?? []}>
                {can('document.upload') && (
                  <Button size="sm" variant="outline" onClick={upload.open}>
                    <FileUp /> Upload the missing statement
                  </Button>
                )}
              </MissingPeriods>
              {list.length === 0 ? (
                <p className="rounded-md border border-dashed px-3 py-4 text-sm text-muted-foreground">No statement is on file for this account yet.</p>
              ) : (
                <GridTable
                  id="statements"
                  section="bankStatements"
                  exportName={`Statements of ${a.label}`}
                  actions={statementActions}
                  caption={`Statements of ${a.label}`}
                  columns={statementColumns}
                  rows={list}
                  rowKey={(s) => s.id}
                  defaultSort={{ key: 'period', dir: 'desc' }}
                />
              )}
            </section>
          ))}
          {orphans.length > 0 && (
            <section aria-labelledby="st-other" className="grid gap-2">
              <h2 id="st-other" className="text-[15px] font-semibold text-heading">
                Other statements on file
              </h2>
              <GridTable id="statements" section="bankStatements" exportName="Other statements" actions={statementActions} caption="Other statements on file" columns={statementColumns} rows={orphans} rowKey={(s) => s.id} defaultSort={{ key: 'period', dir: 'desc' }} />
            </section>
          )}
        </div>
      )}

      <PartiesFound clientId={clientId} />

      <Dialog open={!!opening} onOpenChange={(o) => !o && setOpening(null)}>
        <DialogContent aria-describedby={undefined} className="max-w-xl gap-5 rounded-2xl p-7">
          <DialogHeader>
            <DialogTitle className="text-2xl">Opening balance of {opening?.label}</DialogTitle>
            <DialogDescription>The balance before the first row on file, as at the day before it.</DialogDescription>
          </DialogHeader>
          {opening && (
            <OpeningBalance
              compact
              clientId={clientId}
              account={opening}
              statement={stmts.data?.results
                .filter((s) => s.bank_account === opening.id)
                .sort((x, y) => x.period_start.localeCompare(y.period_start))[0]}
              onDone={() => {
                toast.success('Opening balance confirmed')
                setOpening(null)
              }}
            />
          )}
        </DialogContent>
      </Dialog>

      {renaming && <RenameLedger clientId={clientId} account={renaming} onClose={() => setRenaming(null)} />}
      {tidying && (
        <TidyAccount
          clientId={clientId}
          account={tidying.account}
          mode={tidying.mode}
          others={accounts.data?.results ?? []}
          onClose={() => setTidying(null)}
        />
      )}
      {viewing && <StatementRows clientId={clientId} statement={viewing} onClose={() => setViewing(null)} />}

      <Confirm
        open={!!removing}
        onOpenChange={(o) => !o && setRemoving(null)}
        title="Remove this statement?"
        confirmLabel="Remove statement"
        destructive
        onConfirm={async () => {
          const r = await raw.delete<{ rows: number; entries: number }>(`${V1}/clients/${clientId}/statements/${removing!.id}/`)
          await invalidate()
          toast.success(`Removed ${plural(r?.rows ?? 0, 'row')} and ${plural(r?.entries ?? 0, 'entry', 'entries')}`)
        }}
      >
        <p>
          {removing && (
            <>
              {removing.bank_account_label}, {formatDate(removing.period_start)} to {formatDate(removing.period_end)}:{' '}
              {plural(removing.rows_held ?? removing.transaction_count, 'row')}.
            </>
          )}
        </p>
        <p>
          Its rows and every entry posted from them are removed from the books. Each removed entry is kept in the change log. Rules and
          parties learned from it stay. This is refused if any of its entries are in signed-off books.
        </p>
      </Confirm>
    </div>
  )
}

function RenameLedger({ clientId, account, onClose }: { clientId: string; account: BankAccount; onClose: () => void }) {
  const [name, setName] = useState(account.ledger_name ?? '')
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const invalidate = useInvalidateClient(clientId)
  async function save() {
    setSaving(true)
    try {
      const r = await raw.patch<{ posted_lines?: number }>(`${V1}/clients/${clientId}/bank-accounts/${account.id}/`, { ledger_name: name.trim() })
      await invalidate()
      toast.success('Ledger renamed', { description: r?.posted_lines ? `${plural(r.posted_lines, 'posted line')} moved with it.` : undefined })
      onClose()
    } catch (e) {
      setError(messageOf(e))
    } finally {
      setSaving(false)
    }
  }
  return (
    <Dialog open onOpenChange={(o) => !o && !saving && onClose()}>
      <DialogContent aria-describedby={undefined}>
        <DialogHeader>
          <DialogTitle>Ledger name for {account.label}</DialogTitle>
          <DialogDescription>Must match the bank ledger’s name in the client’s Tally company exactly, or Tally creates a second one.</DialogDescription>
        </DialogHeader>
        <Field label="Ledger name" error={error ?? undefined}>
          {(p) => <Input {...p} autoFocus value={name} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && void save()} />}
        </Field>
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button onClick={() => void save()} loading={saving} disabled={!name.trim()}>Save</Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}

function StatementRows({ clientId, statement, onClose }: { clientId: string; statement: Statement; onClose: () => void }) {
  const size = usePageSize('statements')
  const [page, setPage] = useState(1)
  // A year's statement has hundreds of rows: only the page being looked at is fetched, and the last one stays up while the next arrives.
  const rows = useQuery({ ...statementRowsPage(clientId, statement.id, page, size), placeholderData: keepPreviousData })
  const total = rows.data?.count ?? 0
  const pages = Math.max(1, Math.ceil(total / size))
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-5xl" aria-describedby={undefined}>
        <DialogHeader>
          <DialogTitle>
            {statement.bank_account_label}: {formatDate(statement.period_start)} to {formatDate(statement.period_end)}
          </DialogTitle>
          <DialogDescription>
            As read from the statement. To decide where these go, use{' '}
            <Link to="/clients/$clientId/review" params={{ clientId }} search={{ stage: 'unresolved', statement: statement.id }} className="underline" onClick={onClose}>
              Review this statement
            </Link>
            .
          </DialogDescription>
        </DialogHeader>
        {rows.isPending ? (
          <Spinner />
        ) : rows.error ? (
          <ErrorState error={rows.error} />
        ) : (
          <GridTable
            id="statement-rows"
            section="statements"
            exportName={`${statement.bank_account_label} ${formatDate(statement.period_start)} to ${formatDate(statement.period_end)}`}
            server={{ page: Math.min(page, pages), pages, total, size, setPage }}
            caption={`Rows of the ${statement.bank_account_label} statement`}
            rows={rows.data.results}
            rowKey={(r) => String(r.id)}
            columns={[
              { key: 'date', header: 'Date', value: (r) => r.value_date, text: (r) => formatDate(r.value_date), cell: (r) => <span className="num">{formatDate(r.value_date)}</span> },
              { key: 'narration', header: 'Narration', optional: false, className: 'max-w-md truncate', value: (r) => r.narration, cell: (r) => <span title={r.narration}>{r.narration}</span> },
              { key: 'w', header: 'Withdrawal', align: 'right', value: (r) => (r.is_debit ? r.amount_paise : null), text: (r) => (r.is_debit ? formatPaise(r.amount_paise, { symbol: false }) : ''), cell: (r) => (r.is_debit ? <Money display={r.amount_display} /> : <span className="text-faint" aria-hidden>–</span>) },
              { key: 'd', header: 'Deposit', align: 'right', value: (r) => (r.is_debit ? null : r.amount_paise), text: (r) => (r.is_debit ? '' : formatPaise(r.amount_paise, { symbol: false })), cell: (r) => (!r.is_debit ? <Money display={r.amount_display} /> : <span className="text-faint" aria-hidden>–</span>) },
              { key: 'b', header: 'Balance', align: 'right', priority: 2, value: (r) => r.balance_paise, text: (r) => (r.balance_paise == null ? '' : formatPaise(r.balance_paise, { symbol: false })), cell: (r) => <Money display={r.balance_display} /> },
            ]}
          />
        )}
      </DialogContent>
    </Dialog>
  )
}


/** Remove an account opened by mistake, or merge a duplicate into the account it should be. The server refuses anything that would
 *  lose or double money (posted entries, statements on the same days, different openings) and says why; nothing posted is moved. */
function TidyAccount({
  clientId,
  account,
  mode,
  others,
  onClose,
}: {
  clientId: string
  account: BankAccount
  mode: 'remove' | 'merge'
  others: BankAccount[]
  onClose: () => void
}) {
  const invalidate = useInvalidateClient(clientId)
  const choices = others.filter((o) => o.id !== account.id && o.kind === account.kind)
  const [into, setInto] = useState<string>(choices[0]?.id ?? '')
  const target = choices.find((c) => c.id === into)

  async function go() {
    if (mode === 'remove') {
      await raw.post(`${V1}/clients/${clientId}/bank-accounts/${account.id}/remove/`, {})
      await invalidate()
      toast.success(`${account.label} removed`)
    } else {
      const r = await raw.post<{ statements: number; rows: number }>(`${V1}/clients/${clientId}/bank-accounts/${account.id}/merge/`, { into })
      await invalidate()
      toast.success(`${account.label} merged into ${target?.label ?? 'the account'}`, {
        description: `${plural(r.statements, 'statement')} and ${plural(r.rows, 'row')} moved.`,
      })
    }
    onClose()
  }

  if (mode === 'merge' && choices.length === 0) {
    return (
      <Confirm open onOpenChange={(o) => !o && onClose()} title="Nothing to merge into" confirmLabel="Close" onConfirm={async () => onClose()}>
        <p>This client has no other {account.kind === 'BANK' ? 'bank' : account.kind.toLowerCase()} account to merge {account.label} into.</p>
      </Confirm>
    )
  }

  return (
    <Confirm
      open
      onOpenChange={(o) => !o && onClose()}
      title={mode === 'remove' ? `Remove ${account.label}?` : `Merge ${account.label} into another account?`}
      confirmLabel={mode === 'remove' ? 'Remove account' : `Merge into ${target?.label ?? '…'}`}
      destructive={mode === 'remove'}
      onConfirm={go}
    >
      {mode === 'remove' ? (
        <p>
          The account has no statements and nothing posted to its ledger, so nothing in the books changes. Its ledger,
          <b> {account.ledger_name}</b>, goes with it unless something else still uses it. The removal is kept in the audit trail.
        </p>
      ) : (
        <div className="grid gap-3">
          <p>
            Its statements and their rows move to the account you choose, and <b>{account.label}</b> is removed. Nothing posted is moved: if
            anything is posted to {account.ledger_name}, remove that statement first and upload it to the right account. It is refused if the two
            accounts have statements for the same days.
          </p>
          <Field label="Merge into">
            {(props) => (
              <Select {...props} value={into} onChange={(e) => setInto(e.target.value)}>
                {choices.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.label}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        </div>
      )}
    </Confirm>
  )
}
