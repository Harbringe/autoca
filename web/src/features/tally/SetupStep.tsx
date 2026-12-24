// The one step that brings a client in from Tally: choose every file together (the ledger list, the voucher exports, the bank reports) and see the
// ledgers and bank accounts they imply, each with the group the files suggest and why. Change anything that is wrong, untick what you do not
// want, then press the button: the ledgers and accounts are created and the rest is imported straight after (opening balances, then the
// vouchers). Nothing is created until you press the button, and a ledger the client already has is never touched. The cards below this one
// import a single kind of file on its own.

import { useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { CheckCircle2, FileUp } from 'lucide-react'
import { waitForJob } from '@/api/jobs'
import { bankAccounts, useInvalidateClient } from '@/api/queries/clients'
import {
  isReadJob,
  useConfirmMasters,
  useConfirmVouchers,
  useDiscover,
  usePostAll,
  useSetup,
  useStageBankReports,
  useStageMasters,
  useStageVouchers,
  type AccountProposal,
  type Discovery,
} from '@/api/queries/tallyImport'
import { GROUP_LABEL, LEDGER_GROUPS } from '@/api/types'
import { GridTable } from '@/components/ca/GridTable'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Checkbox, Select } from '@/components/ui/controls'
import { plural } from '@/lib/format'
import { toast } from '@/lib/toast'
import { importEverything, type ChosenFile } from './importEverything'

const messageOf = (error: unknown) => (error instanceof Error && error.message ? error.message : 'Something went wrong. Try again.')

const inputClass = 'h-9 rounded-md border border-input bg-card px-2 text-sm'

/** The year that starts the Indian financial year the person is probably importing. */
const defaultYear = () => {
  const now = new Date()
  return now.getMonth() >= 3 ? now.getFullYear() : now.getFullYear() - 1
}

export function SetupStep({ clientId }: { clientId: string }) {
  const discover = useDiscover(clientId)
  const setup = useSetup(clientId)
  const stageVouchers = useStageVouchers(clientId)
  const confirmVouchers = useConfirmVouchers(clientId)
  const postAll = usePostAll(clientId)
  const stageMasters = useStageMasters(clientId)
  const confirmMasters = useConfirmMasters(clientId)
  const stageBank = useStageBankReports(clientId)
  const queryClient = useQueryClient()
  const invalidateClient = useInvalidateClient(clientId)
  const [working, setWorking] = useState<string | null>(null)
  const [summary, setSummary] = useState<string[]>([])
  const input = useRef<HTMLInputElement>(null)
  const [files, setFiles] = useState<File[]>([])
  const [found, setFound] = useState<Discovery | null>(null)
  const [groups, setGroups] = useState<Record<string, string>>({})
  const [skipped, setSkipped] = useState<Set<string>>(new Set())
  const [accounts, setAccounts] = useState<Record<string, AccountProposal>>({})
  const [named, setNamed] = useState<Record<string, string>>({})
  const [done, setDone] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  async function read(chosen: File[], bankLedgers: Record<string, string>) {
    setError(null)
    setDone(null)
    try {
      const result = await discover.mutateAsync({ files: chosen, bankLedgers })
      setFound(result)
      setGroups(Object.fromEntries(result.ledgers.map((p) => [p.name, p.group])))
      setSkipped(new Set())
      setAccounts(Object.fromEntries(result.accounts.map((a) => [a.ledger, a])))
    } catch (e) {
      setFound(null)
      setError(messageOf(e))
    }
  }

  async function choose(list: FileList | null) {
    const chosen = Array.from(list ?? [])
    if (!chosen.length) return
    setFiles(chosen)
    setNamed({})
    await read(chosen, {})
  }

  const chosenLedgers = found?.ledgers.filter((p) => !skipped.has(p.name)) ?? []
  const chosenAccounts = Object.values(accounts).filter((a) => !skipped.has(a.ledger))
  const unnamed = found?.reports.filter((r) => !r.ledger) ?? []

  const kinds = found?.files ?? []
  // What is imported after the ledgers and accounts exist: the vouchers, the ledger list's opening balances, bank reports when there are no vouchers.
  const toImport = kinds.some((k) => k.kind === 'vouchers' || k.kind === 'ledgers' || k.kind === 'bank_report')
  const hasVouchers = kinds.some((k) => k.kind === 'vouchers')

  async function create() {
    setError(null)
    setSummary([])
    try {
      const result = await setup.mutateAsync({
        ledgers: chosenLedgers.map((p) => ({ name: p.name, group: groups[p.name] ?? p.group })),
        accounts: chosenAccounts,
      })
      const waiting = result.waiting_for_a_number.length
      const made = `${plural(result.ledgers, 'ledger')} created, ${plural(result.accounts, 'bank account')} opened.`
      toast.success(`${plural(result.ledgers, 'ledger')} created`)
      if (waiting) {
        setDone(`${made} ${plural(waiting, 'account')} still need${waiting === 1 ? 's' : ''} a number: type it and press the button again.`)
        return
      }
      if (!toImport) {
        setDone(`${made} Now import the vouchers below.`)
        setFound(null)
        return
      }
      setDone(made)
      const chosen: ChosenFile[] = files.map((file, i) => {
        const read = kinds[i]?.file === file.name ? kinds[i] : kinds.find((k) => k.file === file.name)
        return { file, kind: read?.kind ?? 'ignored', dateFrom: read?.date_from, voucherTypes: read?.voucher_types }
      })
      try {
        const lines = await importEverything(chosen, found?.reports ?? [], {
          stageVouchers: (file, voucherTypes) => stageVouchers.mutateAsync({ file, voucherTypes }),
          isReadJob,
          waitForRead: (job) => waitForJob(job, (j) => setWorking(j.message || 'Reading the file…')),
          confirmVouchers: (runId) => confirmVouchers.mutateAsync({ runId }),
          postAll: () => postAll.mutateAsync({}),
          stageMasters: (file, financialYear) => stageMasters.mutateAsync({ file, financialYear, includeOpenings: true }),
          confirmMasters: (runId) => confirmMasters.mutateAsync({ runId, resolutions: [] }),
          stageBankReports: (reports) => stageBank.mutateAsync({ reports }),
          bankAccounts: async () => (await queryClient.fetchQuery({ ...bankAccounts(clientId), staleTime: 0 })).results,
          say: setWorking,
          defaultYear: defaultYear(),
        })
        setSummary(lines)
      } finally {
        setWorking(null)
        void invalidateClient()
        void queryClient.invalidateQueries({ queryKey: ['tally-voucher-runs', clientId] })
      }
      setFound(null)
    } catch (e) {
      setError(messageOf(e))
    }
  }

  return (
    <Card className="grid gap-3 p-4">
      <h2 className="font-medium">Import everything from your Tally files</h2>
      <p className="text-sm text-muted-foreground">
        The one step that does it all. Choose every file together: Tally&apos;s list of ledgers, the voucher exports and the bank reports. The ledgers, bank
        accounts and groups are created from them (exactly Tally&apos;s groups when the ledger list is included), then the opening balances and the vouchers are
        imported straight after. You check the ledgers before anything is created. The cards further down are for importing one kind of file on its own.
      </p>
      <div>
        <input
          ref={input}
          type="file"
          multiple
          accept=".xml,.json,text/xml,application/json,.xlsx,.csv"
          aria-label="Tally files"
          className="sr-only"
          onChange={(e) => {
            void choose(e.target.files)
            e.target.value = ''
          }}
        />
        <Button variant="outline" loading={discover.isPending} onClick={() => input.current?.click()}>
          <FileUp aria-hidden /> Choose the Tally files
        </Button>
      </div>

      {error && (
        <Card tone="danger" role="alert" className="p-3 text-sm">
          {error}
        </Card>
      )}

      {found && (
        <div className="grid gap-3">
          <div role="status" className="rounded-md border border-accent-edge bg-accent p-3 text-sm text-accent-foreground" data-testid="not-imported-yet">
            <b>Nothing is imported yet.</b> This is only a preview of what is in {files.length === 1 ? 'the file' : 'the files'}. Check the ledgers, then press the green Create button at the
            bottom.
          </div>
          {hasVouchers && found.master_files === 0 && found.ledgers.length > 0 && (
            <div role="note" className="rounded-md border border-accent-edge p-3 text-sm" data-testid="no-ledger-list">
              <p className="font-semibold text-accent-foreground">Tally’s list of ledgers is not among these files.</p>
              <p className="mt-1 text-foreground">
                Without it the groups below are worked out from the vouchers, and no opening balances come in, so bank, cash and party balances will not equal Tally’s. In Tally, export
                Masters &gt; Ledgers with opening balances and choose it together with the vouchers. You can also go on now and set the openings later.
              </p>
            </div>
          )}
          <p className="text-sm" data-testid="discovery">
            {plural(found.vouchers, 'voucher')} in {plural(found.voucher_files, 'file')}, {plural(found.reports.length, 'bank report')} and{' '}
            {plural(found.master_files, 'ledger list')}. {found.ledgers.length} ledgers and {found.accounts.length} bank accounts are not in this client yet.
            {!hasVouchers && found.master_files === 0 && found.ledgers.length > 0 && (
              <>
                {' '}
                Their groups are guesses from the money; add Tally&apos;s ledger list (Masters &gt; Ledgers, exported from Tally) to use the real groups.
              </>
            )}
          </p>

          {found.ignored.length > 0 && (
            <div role="status" className="rounded-md border border-warning/40 bg-warning-bg p-3 text-sm" data-testid="ignored">
              <p className="font-medium">{plural(found.ignored.length, 'file')} could not be used and {found.ignored.length === 1 ? 'was' : 'were'} left out:</p>
              <ul className="mt-1 list-disc pl-5 text-muted-foreground">
                {found.ignored.map((f) => (
                  <li key={f.file}>
                    <span className="font-mono">{f.file}</span>: {f.reason}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {unnamed.map((r) => (
            <div key={r.file} className="flex flex-wrap items-end gap-2 text-sm">
              <label className="grid gap-1">
                Which bank ledger is {r.file} the report of?
                <input
                  className={`${inputClass} w-80`}
                  aria-label={`Bank ledger of ${r.file}`}
                  value={named[r.file] ?? ''}
                  onChange={(e) => setNamed((cur) => ({ ...cur, [r.file]: e.target.value }))}
                  placeholder="The ledger's name in Tally"
                />
              </label>
              <Button variant="outline" disabled={!(named[r.file] ?? '').trim()} onClick={() => void read(files, named)}>
                Read again
              </Button>
            </div>
          ))}

          {found.accounts.length > 0 && (
            <div className="grid gap-2">
              <h3 className="text-sm font-medium">Bank accounts</h3>
              {found.accounts.map((a) => {
                const mine = accounts[a.ledger] ?? a
                return (
                  <div key={a.ledger} className="flex flex-wrap items-center gap-2 text-sm">
                    <Checkbox
                      label={a.ledger}
                      checked={!skipped.has(a.ledger)}
                      onChange={(e) =>
                        setSkipped((cur) => {
                          const next = new Set(cur)
                          if (e.target.checked) next.delete(a.ledger)
                          else next.add(a.ledger)
                          return next
                        })
                      }
                    />
                    <span className="text-muted-foreground">{a.kind === 'LOAN' ? 'loan / cash credit' : 'bank'}</span>
                    <input
                      className={`${inputClass} w-24`}
                      aria-label={`Bank code for ${a.ledger}`}
                      value={mine.bank_code}
                      onChange={(e) => setAccounts((cur) => ({ ...cur, [a.ledger]: { ...mine, bank_code: e.target.value } }))}
                    />
                    <input
                      className={`${inputClass} w-44`}
                      aria-label={`Account number for ${a.ledger}`}
                      placeholder="Account number"
                      value={mine.account_number}
                      onChange={(e) => setAccounts((cur) => ({ ...cur, [a.ledger]: { ...mine, account_number: e.target.value } }))}
                    />
                  </div>
                )
              })}
            </div>
          )}

          {found.ledgers.length > 0 && (
            <div className="grid gap-1">
              <h3 className="text-sm font-medium">Ledgers</h3>
              <GridTable
                id="tally-setup-ledgers"
                section="proposals"
                caption="Ledgers in the file"
                rows={found.ledgers}
                resetKey={`${found.ledgers.length}`}
                rowKey={(p) => p.name}
                columns={[
                  {
                    key: 'name',
                    header: 'Ledger',
                    optional: false,
                    value: (p) => p.name,
                    cell: (p) => (
                      <Checkbox
                          label={p.name}
                          checked={!skipped.has(p.name)}
                          onChange={(e) =>
                            setSkipped((cur) => {
                              const next = new Set(cur)
                              if (e.target.checked) next.delete(p.name)
                              else next.add(p.name)
                              return next
                            })
                          }
                        />
                    ),
                  },
                  {
                    key: 'group',
                    header: 'Group',
                    optional: false,
                    value: (p) => GROUP_LABEL[groups[p.name] ?? p.group] ?? p.group,
                    cell: (p) => (
                      <Select
                          aria-label={`Group for ${p.name}`}
                          className="w-56"
                          value={groups[p.name] ?? p.group}
                          onChange={(e) => setGroups((cur) => ({ ...cur, [p.name]: e.target.value }))}
                        >
                          {LEDGER_GROUPS.map(([g, l]) => (
                            <option key={g} value={g}>
                              {l}
                            </option>
                          ))}
                        </Select>
                    ),
                  },
                  {
                    key: 'why',
                    header: 'Why',
                    value: (p) => `${p.unsure ? 'Check this one: ' : ''}${p.reason}`,
                    cell: (p) => (
                      <span className={p.unsure ? 'text-warning' : 'text-muted-foreground'}>
                        {p.unsure ? 'Check this one: ' : ''}
                        {p.reason}
                      </span>
                    ),
                  },
                ]}
              />
            </div>
          )}

          <div className="sticky bottom-0 z-10 -mx-4 flex flex-wrap items-center gap-x-3 gap-y-2 border-t bg-card px-4 py-3">
            <Button
              loading={setup.isPending || working !== null}
              disabled={chosenLedgers.length + chosenAccounts.length === 0 && !toImport}
              onClick={() => void create()}
            >
              Create {plural(chosenLedgers.length, 'ledger')} and {plural(chosenAccounts.length, 'bank account')}
              {hasVouchers ? ', then import the vouchers' : toImport ? ', then import the rest' : ''}
            </Button>
            {!setup.isPending && working === null && <span className="text-sm text-muted-foreground">Nothing is imported until you press this.</span>}
          </div>
        </div>
      )}

      {working && (
        <p role="status" aria-label="Importing" className="text-sm text-muted-foreground">
          {working}
        </p>
      )}
      {done && (
        <div className="flex items-center gap-2 text-sm font-medium">
          <CheckCircle2 className="size-4 text-success" aria-hidden /> {done}
        </div>
      )}
      {summary.length > 0 && (
        <ul aria-label="What was imported" className="grid list-disc gap-1 pl-5 text-sm">
          {summary.map((line) => (
            <li key={line}>{line}</li>
          ))}
          <li className="list-none text-muted-foreground">Follow what is posting under Imports below.</li>
        </ul>
      )}
    </Card>
  )
}
