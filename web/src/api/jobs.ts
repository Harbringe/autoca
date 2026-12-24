import { raw } from './client'
import type { FileProblem, Job } from './types'

/**
 * Follow a job until it finishes. Work runs inline on the server today, so the job is
 * normally finished already; this keeps working unchanged when it moves to a worker.
 * Polling, not a stream, so it works the same in a browser and in a desktop shell.
 */
export async function waitForJob(job: Job, onUpdate?: (job: Job) => void): Promise<Job> {
  let current = job
  let delay = 500
  while (current.status === 'PENDING' || current.status === 'RUNNING') {
    await new Promise((resolve) => setTimeout(resolve, delay))
    current = await raw.get<Job>(`/api/v1/jobs/${current.id}/`)
    onUpdate?.(current)
    delay = Math.min(delay * 1.5, 3000)
  }
  return current
}

/**
 * What to tell a person whose job is still waiting in the queue, or null when nothing needs saying. How many are ahead is approximate (others
 * finish or arrive between polls), so it is never shown as a time. "Not running" is said only when a reader has not looked at the queue AND the
 * job has waited two minutes: a pending job alone is not proof that nobody is reading.
 */
export function waitingNote(job: Job | undefined, now: number = Date.now()): string | null {
  if (!job || job.status !== 'PENDING') return null
  const waited = now - new Date(job.created_at).getTime()
  if (job.reader_running === false && waited > 2 * 60 * 1000) {
    return 'The reader is not running right now. Your file is safe and will be read as soon as it starts.'
  }
  const ahead = job.queue_ahead ?? 0
  if (ahead > 0) return `Waiting its turn: ${ahead} ${ahead === 1 ? 'file is' : 'files are'} ahead of this one.`
  return 'Waiting to be read.'
}

/** The places a refused file goes wrong, when the reader could name them. */
export function fileProblems(job: Job): FileProblem[] {
  const problems = (job.result as { problems?: unknown } | null | undefined)?.problems
  return Array.isArray(problems) ? (problems as FileProblem[]) : []
}

/** What went wrong with an upload, in the words a CA needs, keyed by the job's error code. */
export const UPLOAD_PROBLEMS: Record<string, { title: string; help: string }> = {
  password_required: {
    title: 'This file is password-protected',
    help: 'Enter the password the bank gave you. It is used once to read the file and is not saved.',
  },
  password_incorrect: {
    title: 'That password did not open the file',
    help: 'Check it and try again.',
  },
  no_text_layer: {
    title: 'This PDF is a scan, not a text statement',
    help: 'Download the statement again from net banking as a PDF (not a scan, photo or printout) and upload that file.',
  },
  unsupported_bank: {
    title: 'The statement’s layout was not recognised',
    help: 'Check this is a bank account statement (not a credit card or loan statement). If it is, download it again from net banking in PDF format.',
  },
  columns_not_inferred: {
    title: 'The columns could not be worked out',
    help: 'The date, amount and balance columns were not clear enough to read safely. Try the PDF download from net banking rather than a converted file.',
  },
  balance_chain_broken: {
    title: 'The running balance does not add up',
    help: 'Nothing was imported. The message says which row broke the chain; usually a page is missing or the file was edited.',
  },
  statement_rows_repeated_or_missing: {
    title: 'Some transactions are in this file twice, or missing from it',
    help: 'This usually happens when several statements are joined into one file. Download them from the bank again as separate files, with no dates in common and none left out, then choose them all here together.',
  },
  statement_conflicts_with_another: {
    title: 'This disagrees with a statement already on file',
    help: 'Both cover the same days but print different transactions, so loading it could count money twice.',
  },
  statement_period_missing: {
    title: 'A period is missing before this statement',
    help: 'The last statement on file for this account ends before this one starts. Upload the missing months first, or import this one anyway if the gap is intended.',
  },
  statement_elsewhere: {
    title: 'This file belongs to another client',
    help: 'The same file is already on file for a different client of the firm. Check the client named at the top of this page, and the file.',
  },
  pages_missing: {
    title: 'Pages seem to be missing',
    help: 'The file looks cut off. Download the full statement again and retry.',
  },
  unreadable_file: {
    title: 'The file could not be read',
    help: 'It may be damaged, password-protected or not really a PDF. Download it again from the bank and retry.',
  },
  scan_service_unavailable: {
    title: 'The scan reader is not working',
    help: 'Nothing is wrong with the file. The service that reads scans did not answer; whoever runs AutoCA needs to check its key and settings, then upload the file again.',
  },
  statement_unreadable: {
    title: 'The statement could not be read',
    help: 'Download it again from net banking as a PDF and retry.',
  },
}
