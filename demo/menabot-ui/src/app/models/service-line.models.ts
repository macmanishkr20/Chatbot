/**
 * Service line registry — sent on every chat request and used by the RAG
 * generate node for service-line-aware personalisation (e.g. PQ membership
 * reimbursement, training budgets).
 */
export const SERVICE_LINES: readonly string[] = [
  'Tax',
  'Assurance',
  'Consulting',
  'Strategy & Transactions',
  'Core Business Services',
];
