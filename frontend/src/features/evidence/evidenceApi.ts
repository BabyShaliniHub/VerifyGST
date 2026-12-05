import { requestJson, requestText } from '../../lib/apiClient'

export type EvidenceCategory = 'fact' | 'finding' | 'uncertain' | 'note' | 'evidence'

export type ApiEvidenceRecord = {
  id: string // readable, for example CASE-0001:fact:2
  case_id: string
  case_reference: string
  case_title: string
  case_status: 'open' | 'in_review' | 'closed'
  is_synthetic: boolean
  case_has_gap: boolean
  category: EvidenceCategory
  subject: string
  check: string
  result: string
  explanation: string
  limitations: string
  source: string
  source_available: boolean
  recorded_at: string // UTC, already formatted, empty when the record has no time of its own
  recorded_by: string
}

export type EvidenceListResponse = {
  records: ApiEvidenceRecord[]
  cases_included: number
  cases_total: number
}

export type ReportFormat = 'text' | 'csv'

export function fetchEvidence(signal: AbortSignal): Promise<EvidenceListResponse> {
  return requestJson<EvidenceListResponse>('/api/v1/evidence', { signal })
}

/** The server-built report of one case, as text. */
export function fetchReport(caseId: string, format: ReportFormat): Promise<string> {
  return requestText(`/api/v1/cases/${encodeURIComponent(caseId)}/report?format=${format}`)
}
