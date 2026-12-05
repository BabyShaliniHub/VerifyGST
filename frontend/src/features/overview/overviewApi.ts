import { requestJson } from '../../lib/apiClient'
import type { CasePriority, CaseStatus } from '../investigations/casesApi'

export type OverviewCounts = {
  total: number
  active: number // open or in review
  closed: number
  active_priority: number // active cases with high or medium review priority
  with_gap: number // cases of any status with an evidence gap
}

export type OverviewPriorityCase = {
  id: string
  case_number: number
  case_reference: string
  title: string
  status: CaseStatus
  priority: CasePriority
  updated_at: string
  has_gap: boolean
}

export type OverviewActivity = {
  id: string
  occurred_at: string
  actor: string
  case_id: string
  case_number: number
  case_reference: string
  case_title: string
  title: string // the event in plain words
  detail: string | null
}

export type OverviewResponse = {
  counts: OverviewCounts
  priority_cases: OverviewPriorityCase[]
  recent_activity: OverviewActivity[]
}

export function fetchOverview(signal: AbortSignal): Promise<OverviewResponse> {
  return requestJson<OverviewResponse>('/api/v1/overview', { signal })
}

/** How many trading loops the loop analysis found, and whether its search stopped at its limit. */
export async function fetchLoopCount(signal: AbortSignal): Promise<{ count: number; truncated: boolean }> {
  const body = await requestJson<{ findings?: unknown; truncated?: unknown }>('/api/v1/findings', { signal })
  return {
    count: Array.isArray(body.findings) ? body.findings.length : 0,
    truncated: body.truncated === true,
  }
}
