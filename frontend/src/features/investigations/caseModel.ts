import { checkStateLabels } from '../network-explorer/explorerModel'
import type { ApiHistoryItem, CasePriority, CaseStatus, EvidenceKind } from './casesApi'

export const statusLabels: Record<CaseStatus, string> = {
  open: 'Open',
  in_review: 'In review',
  closed: 'Closed',
}

export const priorityLabels: Record<CasePriority, string> = {
  high: 'High',
  medium: 'Medium',
  low: 'Low',
}

export const priorityRank: Record<CasePriority, number> = { high: 0, medium: 1, low: 2 }

export const evidenceKindLabels: Record<EvidenceKind, string> = {
  invoice: 'Invoice',
  e_way_bill: 'E-way bill',
  payment_record: 'Payment record',
  delivery_record: 'Delivery record',
  correspondence: 'Correspondence',
  other: 'Other',
}

export const EVIDENCE_KINDS = Object.keys(evidenceKindLabels) as EvidenceKind[]

// The moves the server allows. The server enforces them too, so this only decides what to offer.
export const nextStatuses: Record<CaseStatus, CaseStatus[]> = {
  open: ['in_review', 'closed'],
  in_review: ['open', 'closed'],
  closed: ['open'],
}

/** Closing a case and reopening a closed case both need a reason. */
export function reasonRequired(from: CaseStatus, to: CaseStatus): boolean {
  return to === 'closed' || from === 'closed'
}

export function caseReference(caseNumber: number): string {
  return `CASE-${String(caseNumber).padStart(4, '0')}`
}

const dateTime = new Intl.DateTimeFormat('en-IN', { dateStyle: 'medium', timeStyle: 'short' })

export function formatDateTime(iso: string): string {
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? iso : dateTime.format(date)
}

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

export function isUuid(value: string): boolean {
  return UUID_PATTERN.test(value)
}

export function checkResultLabel(result: string | undefined): string {
  if (!result) return 'Unknown'
  return (checkStateLabels as Record<string, string>)[result] ?? result
}

function statusLabelOf(value: string | null): string {
  if (!value) return 'unknown'
  return ((statusLabels as Record<string, string>)[value] ?? value).toLowerCase()
}

const asText = (value: unknown): string | null => (typeof value === 'string' ? value : null)

/** The audit history in plain words. Notes and evidence text are never in the history. */
export function describeHistory(item: ApiHistoryItem): { title: string; detail: string | null } {
  const details = item.details
  switch (item.action) {
    case 'case.opened': {
      const companies = details.companies
      const transactions = details.transactions
      return {
        title: 'Case opened',
        detail:
          typeof companies === 'number' && typeof transactions === 'number'
            ? `${companies} companies, ${transactions} transactions`
            : null,
      }
    }
    case 'case.note_added':
      return { title: 'Note added', detail: null }
    case 'case.evidence_added': {
      const kind = asText(details.kind)
      return {
        title: 'Evidence added',
        detail: kind ? ((evidenceKindLabels as Record<string, string>)[kind] ?? kind) : null,
      }
    }
    case 'case.status_changed': {
      const reason = asText(details.reason)
      return {
        title: `Status changed from ${statusLabelOf(asText(details.from))} to ${statusLabelOf(asText(details.to))}`,
        detail: reason ? `Reason: ${reason}` : null,
      }
    }
    default:
      return { title: item.action, detail: null }
  }
}
