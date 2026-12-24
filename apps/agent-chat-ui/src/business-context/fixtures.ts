// Made-up answers of business-context-service: for the tests and the mock server (`pnpm mock`).

export const SESSION = { name: 'ana@nordsec.com' };
export const READY = { state: 'ready', reason: '', built_at: '2026-12-17T10:00:00+00:00' };
export const FAILED = { state: 'failed', reason: 'no layout', built_at: null };
export const VERSIONS = [
  { id: '20261217T100000Z-0001', at: '2026-12-17T10:00:00+00:00', by: 'PUSH_TOKEN_ACME', change: 'push: text', rollback_of: null, current: true, restorable: true },
  { id: '20261217T090000Z-0000', at: '2026-12-17T09:00:00+00:00', by: 'PUSH_TOKEN_ACME', change: 'push: text', rollback_of: null, current: false, restorable: true },
  { id: '20261216T090000Z-0000', at: '2026-12-16T09:00:00+00:00', by: 'PUSH_TOKEN_ACME', change: 'push: dbt', rollback_of: null, current: false, restorable: false },
];
export const BUILT = {
  product: 'acme',
  version: 'v1',
  files: { 'acme/brand.md': 'Amounts are USD.', 'acme/billings/metrics.md': 'Billings = SUM(amount).', 'acme/billings/README.md': 'Payments and refunds.' },
  tables: [],
};
export const BUILDING = { state: 'building', reason: '', built_at: '2026-12-17T08:00:00+00:00' };
export const TEXT = {
  version: '20261217T100000Z-0001',
  files: {
    'brand.md': { text: 'Amounts are USD.', kind: 'page', by: 'ana@nordsec.com' },
    'billings/metrics.md': { text: 'Billings = SUM(amount).', kind: 'pipeline', by: 'nord-projects/acme@main' },
  },
};
