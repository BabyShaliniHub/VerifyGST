import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Download } from 'lucide-react'
import { errorMessage } from '../../lib/apiClient'
import { downloadText, toCsv } from '../../lib/download'
import {
  fetchEvidence,
  fetchReport,
  type ApiEvidenceRecord,
  type EvidenceCategory,
  type EvidenceListResponse,
  type ReportFormat,
} from './evidenceApi'

const fieldClass = 'rounded-md border border-line bg-surface px-3 py-2'

const categoryLabels: Record<EvidenceCategory, string> = {
  fact: 'Fact',
  finding: 'Rule-based finding',
  uncertain: 'Uncertain information',
  note: 'Investigator note',
  evidence: 'Evidence received',
}
const categories = Object.keys(categoryLabels) as EvidenceCategory[]

type ListState =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'ready'; data: EvidenceListResponse }

type DownloadState = { status: 'idle' } | { status: 'working' } | { status: 'error'; message: string }

const CSV_HEADER = [
  'case_reference',
  'category',
  'subject',
  'check',
  'result',
  'explanation',
  'limitations',
  'source',
  'source_available',
  'recorded_at_utc',
  'recorded_by',
  'data_label',
]

function exportCsv(rows: ApiEvidenceRecord[]) {
  const body = rows.map((r) => [
    r.case_reference,
    r.category,
    r.subject,
    r.check,
    r.result,
    r.explanation,
    r.limitations,
    r.source,
    r.source_available ? 'yes' : 'no',
    r.recorded_at,
    r.recorded_by,
    r.is_synthetic ? 'Synthetic demonstration data' : 'Not marked synthetic',
  ])
  downloadText('verifigst-evidence.csv', '\uFEFF' + toCsv([CSV_HEADER, ...body]), 'text/csv;charset=utf-8')
}

function recordedText(r: ApiEvidenceRecord): string {
  if (!r.recorded_at) return 'Read from the current records when this page was loaded'
  return r.recorded_by ? `${r.recorded_at} by ${r.recorded_by}` : r.recorded_at
}

export default function EvidencePage() {
  const [params] = useSearchParams()
  const [state, setState] = useState<ListState>({ status: 'loading' })
  const [attempt, setAttempt] = useState(0)
  const [search, setSearch] = useState('')
  const [categoryFilter, setCategoryFilter] = useState<'all' | EvidenceCategory>('all')
  const [caseFilter, setCaseFilter] = useState(params.get('case') ?? 'all')
  const [gapsOnly, setGapsOnly] = useState(params.get('gaps') === 'true')
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [download, setDownload] = useState<DownloadState>({ status: 'idle' })

  useEffect(() => {
    const controller = new AbortController()
    void fetchEvidence(controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) setState({ status: 'ready', data })
      },
      (error: unknown) => {
        if (!controller.signal.aborted) setState({ status: 'error', message: errorMessage(error) })
      },
    )
    return () => controller.abort()
  }, [attempt])

  const records = useMemo(() => (state.status === 'ready' ? state.data.records : []), [state])

  const caseOptions = useMemo(() => {
    const seen = new Map<string, string>()
    records.forEach((r) => {
      if (!seen.has(r.case_id)) seen.set(r.case_id, r.case_reference)
    })
    return [...seen.entries()]
  }, [records])

  const visible = useMemo(() => {
    const q = search.trim().toLowerCase()
    return records.filter((r) => {
      if (categoryFilter !== 'all' && r.category !== categoryFilter) return false
      if (caseFilter !== 'all' && r.case_id !== caseFilter) return false
      if (gapsOnly && !r.case_has_gap) return false
      if (q) {
        const text = [r.case_reference, r.subject, r.check, r.result, r.explanation, r.source]
          .join(' ')
          .toLowerCase()
        if (!text.includes(q)) return false
      }
      return true
    })
  }, [records, search, categoryFilter, caseFilter, gapsOnly])

  const retry = () => {
    setState({ status: 'loading' })
    setAttempt((n) => n + 1)
  }

  const clearFilters = () => {
    setSearch('')
    setCategoryFilter('all')
    setCaseFilter('all')
    setGapsOnly(false)
  }

  const selected = records.find((r) => r.id === selectedId)

  const downloadReport = async (record: ApiEvidenceRecord, format: ReportFormat) => {
    setDownload({ status: 'working' })
    try {
      const text = await fetchReport(record.case_id, format)
      const isCsv = format === 'csv'
      downloadText(
        `${record.case_reference}-report.${isCsv ? 'csv' : 'txt'}`,
        isCsv ? '\uFEFF' + text : text,
        isCsv ? 'text/csv;charset=utf-8' : 'text/plain;charset=utf-8',
      )
      setDownload({ status: 'idle' })
    } catch (error) {
      setDownload({ status: 'error', message: errorMessage(error) })
    }
  }

  const anySynthetic = records.some((r) => r.is_synthetic)

  return (
    <section>
      <h1 className="text-2xl font-semibold">Evidence and Reports</h1>
      <p className="mt-2 max-w-3xl">
        A traceable record of what each case rests on. Facts come from transaction records.
        Rule-based findings were saved with the case when it was opened and are indicators, not
        proof. Uncertain information is what could not be established. Investigator notes and
        evidence received were entered by a person.
      </p>

      <p className="mt-4 max-w-3xl border-l-4 border-gold bg-surface px-4 py-3">
        These records are read from the cases stored in the VerifiGST database and are the same
        records the downloadable case report contains. There is no login yet, so notes and evidence
        are recorded as &quot;analyst&quot;. The evidence files themselves are not stored here.
        {anySynthetic && ' Records marked synthetic come from synthetic demonstration data.'}
      </p>

      <div className="mt-6 flex flex-wrap items-end gap-4">
        <div className="flex flex-col gap-1">
          <label htmlFor="ev-search" className="font-medium">
            Search
          </label>
          <input
            id="ev-search"
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Case, company, invoice or check"
            className={`${fieldClass} w-64`}
          />
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor="ev-kind" className="font-medium">
            Kind
          </label>
          <select
            id="ev-kind"
            value={categoryFilter}
            onChange={(e) => setCategoryFilter(e.target.value as 'all' | EvidenceCategory)}
            className={fieldClass}
          >
            <option value="all">All kinds</option>
            {categories.map((c) => (
              <option key={c} value={c}>
                {categoryLabels[c]}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor="ev-case" className="font-medium">
            Case
          </label>
          <select
            id="ev-case"
            value={caseFilter}
            onChange={(e) => setCaseFilter(e.target.value)}
            className={fieldClass}
          >
            <option value="all">All cases</option>
            {caseOptions.map(([id, reference]) => (
              <option key={id} value={id}>
                {reference}
              </option>
            ))}
          </select>
        </div>
        <label className="flex items-center gap-2 pb-2">
          <input
            type="checkbox"
            checked={gapsOnly}
            onChange={(e) => setGapsOnly(e.target.checked)}
            className="h-5 w-5"
          />
          Only cases with evidence gaps
        </label>
        <button type="button" onClick={clearFilters} className={`${fieldClass} hover:bg-canvas`}>
          Clear filters
        </button>
        <button
          type="button"
          onClick={() => exportCsv(visible)}
          disabled={visible.length === 0}
          className={`${fieldClass} inline-flex items-center gap-2 hover:bg-canvas disabled:opacity-50`}
        >
          <Download size={18} aria-hidden="true" />
          Export CSV
        </button>
        {state.status === 'ready' && (
          <span className="pb-2 text-base text-ink/70">
            {visible.length} of {records.length} records
            {state.data.cases_total > state.data.cases_included
              ? ` (from the newest ${state.data.cases_included} of ${state.data.cases_total} cases)`
              : ''}
          </span>
        )}
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-[minmax(0,1fr)_28rem]">
        <div>
          {state.status === 'loading' && (
            <p role="status" className="border border-line bg-surface px-4 py-3">
              Loading the evidence...
            </p>
          )}
          {state.status === 'error' && (
            <div role="alert" className="border-l-4 border-gold bg-surface px-4 py-3">
              <p>The evidence could not be loaded. {state.message}</p>
              <button type="button" onClick={retry} className={`${fieldClass} mt-2 hover:bg-canvas`}>
                Try again
              </button>
            </div>
          )}
          {state.status === 'ready' && records.length === 0 && (
            <p className="border border-line bg-surface px-4 py-3">
              No cases yet, so there is no evidence to show. A case is opened from a trading loop in
              the{' '}
              <Link to="/network" className="text-forest underline underline-offset-2">
                Network Explorer
              </Link>
              .
            </p>
          )}
          {state.status === 'ready' && records.length > 0 && visible.length === 0 && (
            <p className="border border-line bg-surface px-4 py-3">
              No evidence records match these filters.
            </p>
          )}
          {visible.length > 0 && (
            <ul className="divide-y divide-line border border-line bg-surface">
              {visible.map((r) => (
                <li key={r.id}>
                  <button
                    type="button"
                    onClick={() => {
                      setSelectedId(r.id)
                      setDownload({ status: 'idle' })
                    }}
                    aria-current={r.id === selectedId ? 'true' : undefined}
                    className={`w-full px-4 py-3 text-left hover:bg-canvas ${
                      r.id === selectedId ? 'bg-sunken' : ''
                    }`}
                  >
                    <span className="font-semibold">{r.check}</span>: {r.result}
                    <span className="block text-base text-ink/70">
                      {categoryLabels[r.category]} - {r.case_reference} - {r.recorded_at || 'current record'}
                      {r.source_available ? '' : ' - source not available'}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        <aside aria-label="Evidence details" className="border border-line bg-surface p-5">
          {!selected && <p>Select an evidence record to see its details.</p>}
          {selected && (
            <div>
              <h2 className="text-xl font-semibold">{selected.check}</h2>
              <p className="text-base text-ink/70">
                {categoryLabels[selected.category]} - {selected.id}
              </p>
              <dl className="mt-4 flex flex-col gap-3">
                <div>
                  <dt className="font-semibold">Case</dt>
                  <dd>
                    <Link
                      to={`/investigations?case=${encodeURIComponent(selected.case_id)}`}
                      className="text-forest underline underline-offset-2"
                    >
                      {selected.case_reference}
                    </Link>
                    {` - ${selected.case_title}`}
                  </dd>
                </div>
                <div>
                  <dt className="font-semibold">Subject</dt>
                  <dd>{selected.subject}</dd>
                </div>
                <div>
                  <dt className="font-semibold">Result</dt>
                  <dd className="whitespace-pre-wrap">{selected.result}</dd>
                </div>
                {selected.explanation && (
                  <div>
                    <dt className="font-semibold">Explanation</dt>
                    <dd className="whitespace-pre-wrap">{selected.explanation}</dd>
                  </div>
                )}
                <div>
                  <dt className="font-semibold">Limitations</dt>
                  <dd>{selected.limitations}</dd>
                </div>
                <div>
                  <dt className="font-semibold">Source</dt>
                  <dd>{selected.source}</dd>
                </div>
                <div>
                  <dt className="font-semibold">Source available</dt>
                  <dd>
                    {selected.source_available
                      ? 'Yes'
                      : 'No. The source is not stored in VerifiGST or no reference was recorded.'}
                  </dd>
                </div>
                <div>
                  <dt className="font-semibold">Recorded</dt>
                  <dd>{recordedText(selected)}</dd>
                </div>
              </dl>
              <div className="mt-5 flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() => void downloadReport(selected, 'text')}
                  disabled={download.status === 'working'}
                  className={`${fieldClass} inline-flex items-center gap-2 hover:bg-canvas disabled:opacity-50`}
                >
                  <Download size={18} aria-hidden="true" />
                  Report for {selected.case_reference}
                </button>
                <button
                  type="button"
                  onClick={() => void downloadReport(selected, 'csv')}
                  disabled={download.status === 'working'}
                  className={`${fieldClass} inline-flex items-center gap-2 hover:bg-canvas disabled:opacity-50`}
                >
                  <Download size={18} aria-hidden="true" />
                  CSV for {selected.case_reference}
                </button>
              </div>
              {download.status === 'error' && (
                <p role="alert" className="mt-2 border-l-4 border-gold bg-canvas px-3 py-2">
                  {download.message}
                </p>
              )}
            </div>
          )}
        </aside>
      </div>
    </section>
  )
}
