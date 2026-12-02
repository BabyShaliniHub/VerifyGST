import { useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { errorMessage } from '../../lib/apiClient'
import { formatDate } from '../../lib/format'
import { evidenceLabels, formatAmount } from '../network-explorer/explorerModel'
import {
  addEvidence,
  addNote,
  changeStatus,
  type ApiCaseTransaction,
  type CaseDetailResponse,
  type CaseStatus,
  type EvidenceKind,
  type SavedFinding,
} from './casesApi'
import {
  EVIDENCE_KINDS,
  caseReference,
  checkResultLabel,
  describeHistory,
  evidenceKindLabels,
  formatDateTime,
  nextStatuses,
  priorityLabels,
  reasonRequired,
  statusLabels,
} from './caseModel'

const fieldClass = 'rounded-md border border-line bg-surface px-3 py-2'
const buttonClass =
  'inline-flex items-center rounded-md border border-forest bg-forest px-3 py-2 text-white disabled:opacity-50'
const headingClass = 'mt-8 text-lg font-semibold'

type FormState =
  | { status: 'idle' }
  | { status: 'saving' }
  | { status: 'saved'; text: string }
  | { status: 'error'; message: string }

function FormMessage({ state }: { state: FormState }) {
  if (state.status === 'error') {
    return (
      <p role="alert" className="mt-2 border-l-4 border-gold bg-canvas px-3 py-2">
        {state.message}
      </p>
    )
  }
  if (state.status === 'saved') {
    return (
      <p role="status" className="mt-2 text-base text-ink/70">
        {state.text}
      </p>
    )
  }
  return null
}

function StatusSection({
  caseId,
  status,
  onChanged,
}: {
  caseId: string
  status: CaseStatus
  onChanged: () => void
}) {
  const options = nextStatuses[status]
  const [chosen, setChosen] = useState<CaseStatus>(options[0])
  const [reason, setReason] = useState('')
  const [state, setState] = useState<FormState>({ status: 'idle' })
  const target = options.includes(chosen) ? chosen : options[0]
  const required = reasonRequired(status, target)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (required && reason.trim() === '') {
      setState({ status: 'error', message: 'Please give a reason.' })
      return
    }
    setState({ status: 'saving' })
    try {
      await changeStatus(caseId, target, reason)
      setReason('')
      setState({ status: 'saved', text: `The case is now ${statusLabels[target].toLowerCase()}.` })
      onChanged()
    } catch (error) {
      setState({ status: 'error', message: errorMessage(error) })
    }
  }

  return (
    <section aria-labelledby="case-status-heading">
      <h3 id="case-status-heading" className={headingClass}>
        Change the status
      </h3>
      <form onSubmit={submit} className="mt-2 flex flex-col gap-3">
        <div className="flex flex-col gap-1">
          <label htmlFor="case-new-status" className="font-medium">
            Move to
          </label>
          <select
            id="case-new-status"
            value={target}
            onChange={(e) => setChosen(e.target.value as CaseStatus)}
            className={`${fieldClass} w-48`}
          >
            {options.map((option) => (
              <option key={option} value={option}>
                {statusLabels[option]}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor="case-status-reason" className="font-medium">
            {required ? 'Reason (required)' : 'Reason (optional)'}
          </label>
          <textarea
            id="case-status-reason"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            rows={2}
            maxLength={1000}
            className={fieldClass}
          />
        </div>
        <div>
          <button type="submit" disabled={state.status === 'saving'} className={buttonClass}>
            {state.status === 'saving' ? 'Saving...' : 'Change status'}
          </button>
        </div>
        <FormMessage state={state} />
      </form>
    </section>
  )
}

function SavedFindingSection({ finding }: { finding: SavedFinding }) {
  const signals = finding.signals ?? []
  const checks = finding.checks ?? []
  return (
    <section aria-labelledby="case-finding-heading">
      <h3 id="case-finding-heading" className={headingClass}>
        The finding when the case was opened
      </h3>
      {finding.captured_at && (
        <p className="mt-1 text-base text-ink/70">
          Saved {formatDateTime(finding.captured_at)}. It does not change if the data changes later.
        </p>
      )}
      {finding.summary && <p className="mt-2">{finding.summary}</p>}
      {finding.priority_explanation && (
        <p className="text-base text-ink/70">{finding.priority_explanation}</p>
      )}

      {signals.length === 0 ? (
        <p className="mt-3">No additional signals were found. The loop itself is still a pattern worth knowing about.</p>
      ) : (
        <ul className="mt-3 flex flex-col gap-3">
          {signals.map((signal, index) => (
            <li key={signal.code ?? index} className="border-l-4 border-gold bg-canvas px-3 py-2">
              <p className="font-semibold">{signal.title ?? signal.code ?? 'Signal'}</p>
              <dl className="mt-1 flex flex-col gap-1">
                {signal.observed && (
                  <div>
                    <dt className="inline font-semibold">What we saw: </dt>
                    <dd className="inline">{signal.observed}</dd>
                  </div>
                )}
                {signal.may_indicate && (
                  <div>
                    <dt className="inline font-semibold">Why it may matter: </dt>
                    <dd className="inline">{signal.may_indicate}</dd>
                  </div>
                )}
                {signal.does_not_prove && (
                  <div>
                    <dt className="inline font-semibold">What it does not prove: </dt>
                    <dd className="inline">{signal.does_not_prove}</dd>
                  </div>
                )}
              </dl>
            </li>
          ))}
        </ul>
      )}

      {checks.length > 0 && (
        <details className="mt-3">
          <summary className="cursor-pointer font-semibold">Checks that ran on this loop</summary>
          <ul className="mt-2 list-disc pl-5">
            {checks.map((check, index) => (
              <li key={check.code ?? index}>
                {check.title ?? check.code}: {checkResultLabel(check.result)}
              </li>
            ))}
          </ul>
        </details>
      )}
      {finding.disclaimer && <p className="mt-3 text-base text-ink/70">{finding.disclaimer}</p>}
    </section>
  )
}

function NotesSection({
  caseId,
  notes,
  closed,
  onChanged,
}: {
  caseId: string
  notes: CaseDetailResponse['notes']
  closed: boolean
  onChanged: () => void
}) {
  const [body, setBody] = useState('')
  const [state, setState] = useState<FormState>({ status: 'idle' })

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (body.trim() === '') {
      setState({ status: 'error', message: 'Please write a note first.' })
      return
    }
    setState({ status: 'saving' })
    try {
      await addNote(caseId, body)
      setBody('')
      setState({ status: 'saved', text: 'Note added.' })
      onChanged()
    } catch (error) {
      setState({ status: 'error', message: errorMessage(error) })
    }
  }

  return (
    <section aria-labelledby="case-notes-heading">
      <h3 id="case-notes-heading" className={headingClass}>
        Notes ({notes.length})
      </h3>
      <p className="mt-1 text-base text-ink/70">
        Notes cannot be edited or deleted. To correct one, add a new note.
      </p>
      {notes.length === 0 ? (
        <p className="mt-2">No notes yet.</p>
      ) : (
        <ul className="mt-2 divide-y divide-line border border-line">
          {notes.map((note) => (
            <li key={note.id} className="px-3 py-2">
              <p className="whitespace-pre-wrap">{note.body}</p>
              <p className="text-base text-ink/70">
                {note.created_by} - {formatDateTime(note.created_at)}
              </p>
            </li>
          ))}
        </ul>
      )}
      {closed ? (
        <p className="mt-3">This case is closed. Reopen it to add notes.</p>
      ) : (
        <form onSubmit={submit} className="mt-3 flex flex-col gap-2">
          <label htmlFor="case-note" className="font-medium">
            Add a note
          </label>
          <textarea
            id="case-note"
            value={body}
            onChange={(e) => setBody(e.target.value)}
            rows={3}
            maxLength={5000}
            className={fieldClass}
          />
          <div>
            <button type="submit" disabled={state.status === 'saving'} className={buttonClass}>
              {state.status === 'saving' ? 'Saving...' : 'Add note'}
            </button>
          </div>
          <FormMessage state={state} />
        </form>
      )}
    </section>
  )
}

function EvidenceSection({
  caseId,
  evidence,
  transactions,
  names,
  closed,
  onChanged,
}: {
  caseId: string
  evidence: CaseDetailResponse['evidence']
  transactions: ApiCaseTransaction[]
  names: Map<string, string>
  closed: boolean
  onChanged: () => void
}) {
  const [kind, setKind] = useState<EvidenceKind>('invoice')
  const [description, setDescription] = useState('')
  const [reference, setReference] = useState('')
  const [transactionId, setTransactionId] = useState('')
  const [receivedOn, setReceivedOn] = useState('')
  const [state, setState] = useState<FormState>({ status: 'idle' })

  const transactionLabel = (t: ApiCaseTransaction) =>
    `${names.get(t.seller_id) ?? 'A company'} to ${names.get(t.buyer_id) ?? 'a company'}` +
    (t.invoice_reference ? ` (${t.invoice_reference})` : '')

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (description.trim() === '') {
      setState({ status: 'error', message: 'Please describe the evidence.' })
      return
    }
    setState({ status: 'saving' })
    try {
      await addEvidence(caseId, { kind, description, reference, transactionId, receivedOn })
      setDescription('')
      setReference('')
      setTransactionId('')
      setReceivedOn('')
      setState({ status: 'saved', text: 'Evidence recorded.' })
      onChanged()
    } catch (error) {
      setState({ status: 'error', message: errorMessage(error) })
    }
  }

  return (
    <section aria-labelledby="case-evidence-heading">
      <h3 id="case-evidence-heading" className={headingClass}>
        Evidence ({evidence.length})
      </h3>
      <p className="mt-1 text-base text-ink/70">
        This records what was received and where it can be found. The files themselves are not stored
        here. Evidence cannot be edited or deleted.
      </p>
      {evidence.length === 0 ? (
        <p className="mt-2">No evidence recorded yet.</p>
      ) : (
        <ul className="mt-2 divide-y divide-line border border-line">
          {evidence.map((item) => {
            const related = transactions.find((t) => t.id === item.transaction_id)
            return (
              <li key={item.id} className="px-3 py-2">
                <p>
                  <span className="font-semibold">{evidenceKindLabels[item.kind]}:</span> {item.description}
                </p>
                <p className="text-base text-ink/70">
                  {item.reference ? `Reference ${item.reference} - ` : ''}
                  {related ? `About ${transactionLabel(related)} - ` : 'About the case as a whole - '}
                  {item.received_on ? `received ${formatDate(item.received_on)} - ` : ''}
                  recorded by {item.created_by} on {formatDateTime(item.created_at)}
                </p>
              </li>
            )
          })}
        </ul>
      )}
      {closed ? (
        <p className="mt-3">This case is closed. Reopen it to record evidence.</p>
      ) : (
        <form onSubmit={submit} className="mt-3 flex flex-col gap-3">
          <div className="flex flex-col gap-1">
            <label htmlFor="evidence-kind" className="font-medium">
              Kind
            </label>
            <select
              id="evidence-kind"
              value={kind}
              onChange={(e) => setKind(e.target.value as EvidenceKind)}
              className={`${fieldClass} w-56`}
            >
              {EVIDENCE_KINDS.map((option) => (
                <option key={option} value={option}>
                  {evidenceKindLabels[option]}
                </option>
              ))}
            </select>
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor="evidence-description" className="font-medium">
              What was received
            </label>
            <textarea
              id="evidence-description"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={2}
              maxLength={2000}
              className={fieldClass}
            />
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor="evidence-reference" className="font-medium">
              Reference or location (optional)
            </label>
            <input
              id="evidence-reference"
              value={reference}
              onChange={(e) => setReference(e.target.value)}
              maxLength={200}
              className={fieldClass}
            />
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor="evidence-transaction" className="font-medium">
              Relates to
            </label>
            <select
              id="evidence-transaction"
              value={transactionId}
              onChange={(e) => setTransactionId(e.target.value)}
              className={fieldClass}
            >
              <option value="">The case as a whole</option>
              {transactions.map((t) => (
                <option key={t.id} value={t.id}>
                  {transactionLabel(t)}
                </option>
              ))}
            </select>
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor="evidence-received" className="font-medium">
              Date received (optional)
            </label>
            <input
              id="evidence-received"
              type="date"
              value={receivedOn}
              onChange={(e) => setReceivedOn(e.target.value)}
              className={`${fieldClass} w-48`}
            />
          </div>
          <div>
            <button type="submit" disabled={state.status === 'saving'} className={buttonClass}>
              {state.status === 'saving' ? 'Saving...' : 'Record evidence'}
            </button>
          </div>
          <FormMessage state={state} />
        </form>
      )}
    </section>
  )
}

type Props = {
  detail: CaseDetailResponse
  onChanged: () => void
}

export default function CaseDetailPanel({ detail, onChanged }: Props) {
  const { case: record, companies, transactions, notes, evidence, history, finding } = detail
  const names = new Map(companies.map((company) => [company.id, company.name]))
  const loop = companies.map((company) => company.name)
  const closed = record.status === 'closed'

  return (
    <div>
      <header>
        <h2 className="text-xl font-semibold">{caseReference(record.case_number)}</h2>
        <p className="mt-1">{record.title}</p>
        <p className="mt-2 text-base text-ink/70">
          {priorityLabels[record.priority]} review priority - {statusLabels[record.status]}
          {record.is_synthetic ? ' - synthetic demonstration data' : ''}
        </p>
        <p className="text-base text-ink/70">
          Opened {formatDateTime(record.created_at)} by {record.created_by} - last updated{' '}
          {formatDateTime(record.updated_at)}
        </p>
        {closed && record.closure_reason && (
          <p className="mt-2 border-l-4 border-gold bg-canvas px-3 py-2">
            <span className="font-semibold">Closed:</span> {record.closure_reason}
          </p>
        )}
      </header>

      <StatusSection caseId={record.id} status={record.status} onChanged={onChanged} />

      <section aria-labelledby="case-loop-heading">
        <h3 id="case-loop-heading" className={headingClass}>
          The trading loop
        </h3>
        {loop.length > 0 && <p className="mt-1">{[...loop, loop[0]].join(' -> ')}</p>}
        <ul className="mt-2 divide-y divide-line border border-line">
          {transactions.map((t) => (
            <li key={t.id} className="px-3 py-2">
              <span className="font-semibold">
                {names.get(t.seller_id) ?? 'A company'} to {names.get(t.buyer_id) ?? 'a company'}
              </span>
              <span className="block text-base text-ink/70">
                {t.invoice_reference ?? 'No invoice reference'} - {formatAmount(t.amount, t.currency)} -{' '}
                {formatDate(t.occurred_on)} - {evidenceLabels[t.evidence_level]}
              </span>
            </li>
          ))}
        </ul>
        <p className="mt-2 text-base">
          <Link to="/network" className="text-forest underline underline-offset-2">
            See the loop in the Network Explorer
          </Link>
        </p>
      </section>

      <SavedFindingSection finding={finding} />
      <NotesSection caseId={record.id} notes={notes} closed={closed} onChanged={onChanged} />
      <EvidenceSection
        caseId={record.id}
        evidence={evidence}
        transactions={transactions}
        names={names}
        closed={closed}
        onChanged={onChanged}
      />

      <section aria-labelledby="case-history-heading">
        <h3 id="case-history-heading" className={headingClass}>
          History
        </h3>
        <p className="mt-1 text-base text-ink/70">
          Every action is recorded and cannot be changed. There is no login yet, so actions are recorded
          as the fixed label shown.
        </p>
        <ul className="mt-2 divide-y divide-line border border-line">
          {history.map((item) => {
            const described = describeHistory(item)
            return (
              <li key={item.id} className="px-3 py-2">
                <p className="font-semibold">{described.title}</p>
                {described.detail && <p>{described.detail}</p>}
                <p className="text-base text-ink/70">
                  {item.actor} - {formatDateTime(item.occurred_at)}
                </p>
              </li>
            )
          })}
        </ul>
      </section>
    </div>
  )
}
