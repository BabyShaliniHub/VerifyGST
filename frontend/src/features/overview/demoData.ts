export type VerificationStatus = 'verified' | 'failed' | 'unknown' | 'pending'

export type DemoInvoice = {
  id: string
  date: string
  status: VerificationStatus
}

// All records below are synthetic. They describe no real company or transaction.
// Periods are measured back from this fixed date so results are reproducible.
export const REFERENCE_DATE = '2026-10-18'

export const invoices: DemoInvoice[] = [
  { id: 'INV-D-001', date: '2026-06-14', status: 'verified' },
  { id: 'INV-D-002', date: '2026-06-28', status: 'verified' },
  { id: 'INV-D-003', date: '2026-07-09', status: 'failed' },
  { id: 'INV-D-004', date: '2026-07-21', status: 'verified' },
  { id: 'INV-D-005', date: '2026-08-02', status: 'unknown' },
  { id: 'INV-D-006', date: '2026-08-11', status: 'verified' },
  { id: 'INV-D-007', date: '2026-08-19', status: 'verified' },
  { id: 'INV-D-008', date: '2026-08-27', status: 'failed' },
  { id: 'INV-D-009', date: '2026-09-03', status: 'pending' },
  { id: 'INV-D-010', date: '2026-09-08', status: 'verified' },
  { id: 'INV-D-011', date: '2026-09-15', status: 'unknown' },
  { id: 'INV-D-012', date: '2026-09-22', status: 'verified' },
  { id: 'INV-D-013', date: '2026-09-29', status: 'verified' },
  { id: 'INV-D-014', date: '2026-10-02', status: 'failed' },
  { id: 'INV-D-015', date: '2026-10-06', status: 'pending' },
  { id: 'INV-D-016', date: '2026-10-09', status: 'verified' },
  { id: 'INV-D-017', date: '2026-10-13', status: 'unknown' },
  { id: 'INV-D-018', date: '2026-10-16', status: 'verified' },
]
