import { postJson, requestJson } from '../../lib/apiClient'
import type { EvidenceLevel } from '../network-explorer/explorerApi'

export type CaseStatus = 'open' | 'in_review' | 'closed'
export type CasePriority = 'low' | 'medium' | 'high'
export type EvidenceKind =
  | 'invoice'
  | 'e_way_bill'
  | 'payment_record'
  | 'delivery_record'
  | 'correspondence'
  | 'other'

export type ApiCase = {
  id: string
  case_number: number
  title: string
  status: CaseStatus
  priority: CasePriority
  loop_key: string | null
  closure_reason: string | null
  created_by: string
  is_synthetic: boolean
  created_at: string
  updated_at: string
  closed_at: string | null
}

export type ApiCaseListItem = ApiCase & { note_count: number; evidence_count: number }

export type CaseListResponse = {
  cases: ApiCaseListItem[]
  total: number
  limit: number
  offset: number
}

export type ApiCaseCompany = { position: number; id: string; name: string; is_synthetic: boolean }

export type ApiCaseTransaction = {
  position: number
  id: string
  seller_id: string
  buyer_id: string
  invoice_reference: string | null
  amount: string // an exact decimal string such as "4800000.00"
  currency: string
  occurred_on: string
  evidence_level: EvidenceLevel
}

export type ApiNote = {
  id: string
  case_id: string
  body: string
  created_by: string
  created_at: string
}

export type ApiEvidence = {
  id: string
  case_id: string
  transaction_id: string | null
  kind: EvidenceKind
  description: string
  reference: string | null
  received_on: string | null
  created_by: string
  created_at: string
}

export type ApiHistoryItem = {
  id: string
  occurred_at: string
  actor: string
  action: string
  details: Record<string, unknown>
}

// The finding as it was saved when the case was opened. Every field is optional on purpose: the
// page shows what is there and never fails on what is not.
export type SavedSignal = {
  code?: string
  title?: string
  observed?: string
  may_indicate?: string
  does_not_prove?: string
}

export type SavedFinding = {
  summary?: string
  priority?: string
  priority_explanation?: string
  signals?: SavedSignal[]
  not_evaluated?: { code?: string; reason?: string }[]
  checks?: { code?: string; title?: string; result?: string }[]
  disclaimer?: string
  captured_at?: string
}

export type CaseDetailResponse = {
  case: ApiCase
  finding: SavedFinding
  companies: ApiCaseCompany[]
  transactions: ApiCaseTransaction[]
  notes: ApiNote[]
  evidence: ApiEvidence[]
  history: ApiHistoryItem[]
}

export function fetchCases(signal: AbortSignal): Promise<CaseListResponse> {
  return requestJson<CaseListResponse>('/api/v1/cases?limit=100', { signal })
}

export function fetchCase(caseId: string, signal: AbortSignal): Promise<CaseDetailResponse> {
  return requestJson<CaseDetailResponse>(`/api/v1/cases/${encodeURIComponent(caseId)}`, { signal })
}

export function addNote(caseId: string, body: string): Promise<ApiNote> {
  return postJson<ApiNote>(`/api/v1/cases/${encodeURIComponent(caseId)}/notes`, { body })
}

export type NewEvidence = {
  kind: EvidenceKind
  description: string
  reference: string
  transactionId: string // empty means the evidence is about the case as a whole
  receivedOn: string // empty means no date
}

export function addEvidence(caseId: string, input: NewEvidence): Promise<ApiEvidence> {
  return postJson<ApiEvidence>(`/api/v1/cases/${encodeURIComponent(caseId)}/evidence`, {
    kind: input.kind,
    description: input.description,
    reference: input.reference.trim() || null,
    transaction_id: input.transactionId || null,
    received_on: input.receivedOn || null,
  })
}

export function changeStatus(caseId: string, status: CaseStatus, reason: string): Promise<ApiCase> {
  return postJson<ApiCase>(`/api/v1/cases/${encodeURIComponent(caseId)}/status`, {
    status,
    reason: reason.trim() || null,
  })
}

export type OpenCaseResponse = { case: ApiCase; created: boolean }

/** Opens a case for a trading loop, or returns the loop's existing active case (created is false). */
export function openCase(companyIds: string[]): Promise<OpenCaseResponse> {
  return postJson<OpenCaseResponse>('/api/v1/cases', { company_ids: companyIds })
}
