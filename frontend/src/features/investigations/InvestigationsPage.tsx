import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { ApiRequestError, errorMessage } from '../../lib/apiClient'
import CaseDetailPanel from './CaseDetailPanel'
import {
  fetchCase,
  fetchCases,
  type ApiCaseListItem,
  type CaseDetailResponse,
  type CasePriority,
  type CaseStatus,
} from './casesApi'
import { caseReference, formatDateTime, isUuid, priorityLabels, priorityRank, statusLabels } from './caseModel'

type StatusFilter = 'all' | 'active' | CaseStatus
type SortKey = 'updated' | 'priority' | 'number'

type ListState =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'ready'; cases: ApiCaseListItem[]; total: number }

type DetailState = { caseId: string } & (
  | { status: 'error'; message: string; notFound: boolean }
  | { status: 'ready'; detail: CaseDetailResponse }
)

const EMPTY: ApiCaseListItem[] = []
const priorities: CasePriority[] = ['high', 'medium', 'low']
const statuses: CaseStatus[] = ['open', 'in_review', 'closed']
const fieldClass = 'rounded-md border border-line bg-surface px-3 py-2'

function compareCases(sortKey: SortKey) {
  return (a: ApiCaseListItem, b: ApiCaseListItem): number => {
    if (sortKey === 'number') return b.case_number - a.case_number
    if (sortKey === 'priority') {
      return priorityRank[a.priority] - priorityRank[b.priority] || b.updated_at.localeCompare(a.updated_at)
    }
    return b.updated_at.localeCompare(a.updated_at)
  }
}

export default function InvestigationsPage() {
  const [params, setParams] = useSearchParams()
  const selectedId = params.get('case')

  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState<StatusFilter>(
    params.get('status') === 'open' ? 'active' : 'all',
  )
  const [priorityFilter, setPriorityFilter] = useState<'all' | CasePriority>('all')
  const [sortKey, setSortKey] = useState<SortKey>('updated')

  const [list, setList] = useState<ListState>({ status: 'loading' })
  const [listAttempt, setListAttempt] = useState(0)
  const [detail, setDetail] = useState<DetailState | null>(null)
  const [detailAttempt, setDetailAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    void fetchCases(controller.signal).then(
      (response) => {
        if (!controller.signal.aborted) {
          setList({ status: 'ready', cases: response.cases, total: response.total })
        }
      },
      (error: unknown) => {
        if (!controller.signal.aborted) setList({ status: 'error', message: errorMessage(error) })
      },
    )
    return () => controller.abort()
  }, [listAttempt])

  useEffect(() => {
    if (!selectedId || !isUuid(selectedId)) return
    const controller = new AbortController()
    void fetchCase(selectedId, controller.signal).then(
      (response) => {
        if (!controller.signal.aborted) {
          setDetail({ caseId: selectedId, status: 'ready', detail: response })
        }
      },
      (error: unknown) => {
        if (!controller.signal.aborted) {
          setDetail({
            caseId: selectedId,
            status: 'error',
            message: errorMessage(error),
            notFound: error instanceof ApiRequestError && error.status === 404,
          })
        }
      },
    )
    return () => controller.abort()
  }, [selectedId, detailAttempt])

  const cases = list.status === 'ready' ? list.cases : EMPTY

  const visible = useMemo(() => {
    const q = search.trim().toLowerCase()
    return cases
      .filter((c) => {
        if (statusFilter === 'active' && c.status === 'closed') return false
        if (statusFilter !== 'all' && statusFilter !== 'active' && c.status !== statusFilter) return false
        if (priorityFilter !== 'all' && c.priority !== priorityFilter) return false
        if (q && !`${caseReference(c.case_number)} ${c.title}`.toLowerCase().includes(q)) return false
        return true
      })
      .sort(compareCases(sortKey))
  }, [cases, search, statusFilter, priorityFilter, sortKey])

  const selectCase = (id: string) => {
    setParams((prev) => {
      const next = new URLSearchParams(prev)
      next.set('case', id)
      return next
    })
  }

  const reloadAfterChange = () => {
    setListAttempt((n) => n + 1)
    setDetailAttempt((n) => n + 1)
  }

  const retryList = () => {
    setList({ status: 'loading' })
    setListAttempt((n) => n + 1)
  }

  const retryDetail = () => {
    setDetail(null)
    setDetailAttempt((n) => n + 1)
  }

  const clearFilters = () => {
    setSearch('')
    setStatusFilter('all')
    setPriorityFilter('all')
  }

  const current = detail && detail.caseId === selectedId ? detail : null

  return (
    <section>
      <h1 className="text-2xl font-semibold">Investigations</h1>
      <p className="mt-2 max-w-3xl">
        Cases opened from trading loops, with their notes, evidence and history. Findings are
        indicators for investigation, not proof of wrongdoing.
      </p>

      <p className="mt-4 max-w-3xl border-l-4 border-gold bg-surface px-4 py-3">
        Cases are stored in the VerifiGST database. There is no login yet, so every action is recorded
        as the fixed label &quot;analyst&quot;. Notes, evidence and the history cannot be edited or
        deleted: a correction is a new entry.
        {cases.some((c) => c.is_synthetic) && ' Cases marked synthetic were opened from synthetic demonstration data.'}
      </p>

      <div className="mt-6 flex flex-wrap items-end gap-4">
        <div className="flex flex-col gap-1">
          <label htmlFor="case-search" className="font-medium">
            Search
          </label>
          <input
            id="case-search"
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Case number or company"
            className={`${fieldClass} w-64`}
          />
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor="case-status" className="font-medium">
            Status
          </label>
          <select
            id="case-status"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value as StatusFilter)}
            className={fieldClass}
          >
            <option value="all">All statuses</option>
            <option value="active">Open or in review</option>
            {statuses.map((s) => (
              <option key={s} value={s}>
                {statusLabels[s]}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor="case-priority" className="font-medium">
            Review priority
          </label>
          <select
            id="case-priority"
            value={priorityFilter}
            onChange={(e) => setPriorityFilter(e.target.value as 'all' | CasePriority)}
            className={fieldClass}
          >
            <option value="all">All priorities</option>
            {priorities.map((p) => (
              <option key={p} value={p}>
                {priorityLabels[p]}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor="case-sort" className="font-medium">
            Sort by
          </label>
          <select
            id="case-sort"
            value={sortKey}
            onChange={(e) => setSortKey(e.target.value as SortKey)}
            className={fieldClass}
          >
            <option value="updated">Recently updated</option>
            <option value="priority">Review priority</option>
            <option value="number">Case number</option>
          </select>
        </div>
        <button type="button" onClick={clearFilters} className={`${fieldClass} hover:bg-canvas`}>
          Clear filters
        </button>
        {list.status === 'ready' && (
          <span className="pb-2 text-base text-ink/70">
            {visible.length} of {list.cases.length} cases
            {list.total > list.cases.length ? ` (the newest ${list.cases.length} of ${list.total})` : ''}
          </span>
        )}
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-[minmax(0,24rem)_minmax(0,1fr)]">
        <div>
          {list.status === 'loading' && (
            <p role="status" className="border border-line bg-surface px-4 py-3">
              Loading the cases...
            </p>
          )}
          {list.status === 'error' && (
            <div role="alert" className="border-l-4 border-gold bg-surface px-4 py-3">
              <p>The cases could not be loaded. {list.message}</p>
              <button type="button" onClick={retryList} className={`${fieldClass} mt-2 hover:bg-canvas`}>
                Try again
              </button>
            </div>
          )}
          {list.status === 'ready' && list.cases.length === 0 && (
            <p className="border border-line bg-surface px-4 py-3">
              No cases yet. A case is opened from a trading loop in the{' '}
              <Link to="/network" className="text-forest underline underline-offset-2">
                Network Explorer
              </Link>
              .
            </p>
          )}
          {list.status === 'ready' && list.cases.length > 0 && visible.length === 0 && (
            <p className="border border-line bg-surface px-4 py-3">No cases match these filters.</p>
          )}
          {visible.length > 0 && (
            <ul className="divide-y divide-line border border-line bg-surface">
              {visible.map((c) => (
                <li key={c.id}>
                  <button
                    type="button"
                    onClick={() => selectCase(c.id)}
                    aria-current={c.id === selectedId ? 'true' : undefined}
                    className={`w-full px-4 py-3 text-left hover:bg-canvas ${
                      c.id === selectedId ? 'bg-sunken' : ''
                    }`}
                  >
                    <span className="font-semibold">{caseReference(c.case_number)}</span> {c.title}
                    <span className="block text-base text-ink/70">
                      {priorityLabels[c.priority]} review priority - {statusLabels[c.status]}
                      {c.is_synthetic ? ' - synthetic' : ''} - {c.note_count} notes, {c.evidence_count}{' '}
                      evidence - updated {formatDateTime(c.updated_at)}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        <aside aria-label="Case details" className="border border-line bg-surface p-5">
          {!selectedId && <p>Select a case to see its details.</p>}
          {selectedId && !isUuid(selectedId) && (
            <p>
              The reference {selectedId} does not match a case in the database. Choose one from the list.
            </p>
          )}
          {selectedId && isUuid(selectedId) && !current && (
            <p role="status">Loading the case...</p>
          )}
          {current?.status === 'error' && (
            <div role="alert">
              <p>
                {current.notFound
                  ? 'That case does not exist.'
                  : `The case could not be loaded. ${current.message}`}
              </p>
              {!current.notFound && (
                <button type="button" onClick={retryDetail} className={`${fieldClass} mt-2 hover:bg-canvas`}>
                  Try again
                </button>
              )}
            </div>
          )}
          {current?.status === 'ready' && (
            <CaseDetailPanel
              key={current.detail.case.id}
              detail={current.detail}
              onChanged={reloadAfterChange}
            />
          )}
        </aside>
      </div>
    </section>
  )
}
