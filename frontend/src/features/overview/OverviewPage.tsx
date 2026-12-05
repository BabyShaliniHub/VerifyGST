import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { Check, CircleHelp, Clock, X, type LucideIcon } from 'lucide-react'
import { errorMessage } from '../../lib/apiClient'
import { formatDateTime, priorityLabels, statusLabels } from '../investigations/caseModel'
import { REFERENCE_DATE, invoices, type VerificationStatus } from './demoData'
import { fetchLoopCount, fetchOverview, type OverviewResponse } from './overviewApi'

const periodOptions = [
  { value: '30', label: 'Last 30 days' },
  { value: '90', label: 'Last 90 days' },
  { value: 'all', label: 'All demonstration data' },
]

const statusMeta: Record<
  VerificationStatus,
  { label: string; icon: LucideIcon; tone: string }
> = {
  verified: { label: 'Verified', icon: Check, tone: 'text-forest' },
  failed: { label: 'Failed', icon: X, tone: 'text-terracotta' },
  unknown: { label: 'Unknown', icon: CircleHelp, tone: 'text-ink/70' },
  pending: { label: 'Pending verification', icon: Clock, tone: 'text-gold' },
}

const statusOrder: VerificationStatus[] = ['verified', 'failed', 'unknown', 'pending']

type OverviewState =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'ready'; data: OverviewResponse }

type LoopState =
  | { status: 'loading' }
  | { status: 'error' }
  | { status: 'ready'; count: number; truncated: boolean }

function cutoffFor(value: string): string {
  if (value === 'all') return '0000-00-00'
  const ms = Date.parse(REFERENCE_DATE) - Number(value) * 86_400_000
  return new Date(ms).toISOString().slice(0, 10)
}

type FigureProps = {
  to: string
  label: string
  value: number | null // null while loading or when the figure is unavailable
  note?: string
  icon?: LucideIcon
  tone?: string
}

function Figure({ to, label, value, note, icon: Icon, tone = '' }: FigureProps) {
  return (
    <Link to={to} className="block bg-surface px-6 py-4 hover:bg-canvas">
      <span className="flex items-center gap-2 text-base">
        {Icon && <Icon size={18} className={tone} aria-hidden="true" />}
        {label}
      </span>
      <span className={`mt-1 block text-3xl font-semibold tabular-nums ${tone}`}>
        {value === null ? '-' : value}
      </span>
      {note && <span className="block text-base text-ink/70">{note}</span>}
    </Link>
  )
}

export default function OverviewPage() {
  const [period, setPeriod] = useState('30')
  const [overview, setOverview] = useState<OverviewState>({ status: 'loading' })
  const [loops, setLoops] = useState<LoopState>({ status: 'loading' })
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    void fetchOverview(controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) setOverview({ status: 'ready', data })
      },
      (error: unknown) => {
        if (!controller.signal.aborted) setOverview({ status: 'error', message: errorMessage(error) })
      },
    )
    return () => controller.abort()
  }, [attempt])

  // The loop analysis is a separate request, so one failing does not hide the other.
  useEffect(() => {
    const controller = new AbortController()
    void fetchLoopCount(controller.signal).then(
      (result) => {
        if (!controller.signal.aborted) setLoops({ status: 'ready', ...result })
      },
      () => {
        if (!controller.signal.aborted) setLoops({ status: 'error' })
      },
    )
    return () => controller.abort()
  }, [attempt])

  const retry = () => {
    setOverview({ status: 'loading' })
    setLoops({ status: 'loading' })
    setAttempt((n) => n + 1)
  }

  const cutoff = cutoffFor(period)
  const invoiceData = useMemo(() => {
    const periodInvoices = invoices.filter((i) => i.date >= cutoff)
    const counts: Record<VerificationStatus, number> = { verified: 0, failed: 0, unknown: 0, pending: 0 }
    periodInvoices.forEach((i) => {
      counts[i.status] += 1
    })
    return { total: periodInvoices.length, counts }
  }, [cutoff])

  const counts = overview.status === 'ready' ? overview.data.counts : null
  const unavailable = overview.status === 'error' ? 'Unavailable right now' : 'Loading...'

  return (
    <section>
      <h1 className="text-2xl font-semibold">Overview</h1>
      <p className="mt-2 max-w-2xl">
        Operational summary of investigations, trading loops and invoice verification.
      </p>

      <p className="mt-4 max-w-3xl border-l-4 border-gold bg-surface px-4 py-3">
        Case figures, loop counts and activity are read live from the VerifiGST database. The invoice
        verification figures further down are still demonstration data: sample invoices inside the
        frontend that are not connected to stored verification results.
      </p>

      {overview.status === 'error' && (
        <div role="alert" className="mt-4 max-w-3xl border-l-4 border-gold bg-surface px-4 py-3">
          <p>The case figures could not be loaded. {overview.message}</p>
          <button
            type="button"
            onClick={retry}
            className="mt-2 rounded-md border border-line bg-surface px-3 py-2 hover:bg-canvas"
          >
            Try again
          </button>
        </div>
      )}

      <h2 className="mt-8 text-xl font-semibold">Needs attention</h2>
      <p className="mt-1 text-base text-ink/70">Live figures, covering all time.</p>
      <div className="mt-3 grid grid-cols-1 gap-px border border-line bg-line sm:grid-cols-3">
        <Figure
          to="/investigations?status=open"
          label="Investigations requiring review"
          value={counts ? counts.active : null}
          note={counts ? `${counts.total} cases in total, ${counts.closed} closed` : unavailable}
        />
        <Figure
          to="/network"
          label="Trading loops found"
          value={loops.status === 'ready' ? loops.count : null}
          note={
            loops.status === 'ready'
              ? loops.truncated
                ? 'The search stopped at its limit, so there may be more'
                : 'Loops of 2 to 8 companies'
              : loops.status === 'error'
                ? 'Unavailable right now'
                : 'Loading...'
          }
        />
        <Figure
          to="/evidence?gaps=true"
          label="Cases with evidence gaps"
          value={counts ? counts.with_gap : null}
          note={counts ? 'Supporting evidence missing or partial' : unavailable}
        />
      </div>

      <h2 className="mt-8 text-xl font-semibold">Higher-priority open cases</h2>
      {overview.status === 'loading' && <p className="mt-3">Loading...</p>}
      {overview.status === 'ready' && overview.data.priority_cases.length === 0 && (
        <p className="mt-3">No higher-priority open cases right now.</p>
      )}
      {overview.status === 'ready' && overview.data.priority_cases.length > 0 && (
        <ul className="mt-3 divide-y divide-line border border-line bg-surface">
          {overview.data.priority_cases.map((c) => (
            <li key={c.id}>
              <Link
                to={`/investigations?case=${encodeURIComponent(c.id)}`}
                className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 px-4 py-3 hover:bg-canvas"
              >
                <span>
                  <span className="font-semibold">{c.case_reference}</span> {c.title}
                </span>
                <span className="text-base text-ink/70">
                  {priorityLabels[c.priority]} review priority - {statusLabels[c.status]}
                  {c.has_gap ? ' - evidence gap' : ''} - updated {formatDateTime(c.updated_at)}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}

      <h2 className="mt-8 text-xl font-semibold">Recent investigation activity</h2>
      {overview.status === 'loading' && <p className="mt-3">Loading...</p>}
      {overview.status === 'ready' && overview.data.recent_activity.length === 0 && (
        <p className="mt-3">No investigation activity yet.</p>
      )}
      {overview.status === 'ready' && overview.data.recent_activity.length > 0 && (
        <ul className="mt-3 divide-y divide-line border border-line bg-surface">
          {overview.data.recent_activity.map((a) => (
            <li key={a.id}>
              <Link
                to={`/investigations?case=${encodeURIComponent(a.case_id)}`}
                className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 px-4 py-3 hover:bg-canvas"
              >
                <span>
                  <span className="font-semibold">{a.case_reference}</span> {a.title}
                  {a.detail ? ` (${a.detail})` : ''}
                </span>
                <span className="text-base text-ink/70">
                  {a.actor} - {formatDateTime(a.occurred_at)}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}

      <h2 className="mt-8 text-xl font-semibold">Invoice verification (demonstration data)</h2>
      <p className="mt-1 max-w-3xl text-base text-ink/70">
        Synthetic sample invoices, not the invoices you verify on the Verify page.
      </p>
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <label htmlFor="period" className="font-medium">
          Period
        </label>
        <select
          id="period"
          value={period}
          onChange={(e) => setPeriod(e.target.value)}
          className="rounded-md border border-line bg-surface px-3 py-2"
        >
          {periodOptions.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
        <span className="text-base text-ink/70">
          Applies to these sample invoices only, by invoice date.
        </span>
      </div>
      <p className="mt-3 text-base text-ink/70">{invoiceData.total} sample invoices in this period</p>
      <div className="mt-3 grid grid-cols-2 gap-px border border-line bg-line md:grid-cols-4">
        {statusOrder.map((s) => (
          <Figure
            key={s}
            to={`/verify?status=${s}`}
            label={statusMeta[s].label}
            value={invoiceData.counts[s]}
            icon={statusMeta[s].icon}
            tone={statusMeta[s].tone}
          />
        ))}
      </div>
    </section>
  )
}
