import { sortBy } from './table';
import type { TradeRow } from './trade';

export const NOT_RECORDED = 'Not recorded';

export type Group = 'all' | 'review' | 'open';
/** The filters in which more than one value can be chosen. An empty one lets everything through. */
export type FilterName = 'broker' | 'strategy' | 'execution' | 'source' | 'findings' | 'status';

export interface BlotterFilter {
  readonly symbol: string;
  readonly group: Group;
  readonly chosen: Readonly<Record<FilterName, readonly string[]>>;
}

export const NO_FILTER: BlotterFilter = {
  symbol: '',
  group: 'all',
  chosen: { broker: [], strategy: [], execution: [], source: [], findings: [], status: [] },
};

export type ColumnName = 'symbol' | 'quantity' | 'opened' | 'closed' | 'entry' | 'exit' | 'pnl' | 'findings' | 'strategy' | 'broker' | 'execution' | 'source' | 'status';

export interface Sort {
  readonly column: ColumnName;
  readonly descending: boolean;
}

const VALUES: Record<FilterName, (r: TradeRow) => readonly string[]> = {
  broker: (r) => [r.broker ?? NOT_RECORDED],
  strategy: (r) => [r.strategy ?? NOT_RECORDED],
  execution: (r) => r.executionFilter,
  source: (r) => r.sources,
  findings: (r) => findingTexts(r),
  status: (r) => [r.status],
};
const NAMES = Object.keys(VALUES) as FilterName[];

/** The findings by name, or why there are none. */
export function findingTexts(r: TradeRow): readonly string[] {
  if (r.findings.length) return r.findings.map((f) => f.name);
  return [r.check === 'checked' ? 'None' : r.check === 'prices-missing' ? 'Prices missing' : 'Not checked'];
}

const inGroup: Record<Group, (r: TradeRow) => boolean> = {
  all: () => true,
  review: (r) => r.findings.length > 0,
  open: (r) => r.status === 'Open',
};

export function filterRows(rows: readonly TradeRow[], filter: BlotterFilter): TradeRow[] {
  const symbol = filter.symbol.trim().toUpperCase();
  const active = NAMES.filter((name) => filter.chosen[name].length).map((name) => [VALUES[name], new Set(filter.chosen[name])] as const);
  return rows.filter((r) => inGroup[filter.group](r) && r.symbol.includes(symbol) && active.every(([values, wanted]) => values(r).some((v) => wanted.has(v))));
}

/** Every value that occurs in the session, so that a choice in one filter never removes a choice in another. */
export function filterOptions(rows: readonly TradeRow[]): Record<FilterName, string[]> {
  const options = (name: FilterName) => [...new Set(rows.flatMap(VALUES[name]))].sort((a, b) => a.localeCompare(b, 'en'));
  return Object.fromEntries(NAMES.map((name) => [name, options(name)])) as Record<FilterName, string[]>;
}

export function countGroups(rows: readonly TradeRow[]): Record<Group, number> {
  return { all: rows.length, review: rows.filter(inGroup.review).length, open: rows.filter(inGroup.open).length };
}

export function isFiltered(filter: BlotterFilter): boolean {
  return filter.symbol.trim() !== '' || filter.group !== 'all' || NAMES.some((name) => filter.chosen[name].length > 0);
}

const SORT_BY: Record<ColumnName, (r: TradeRow) => string | number | null> = {
  symbol: (r) => r.symbol,
  quantity: (r) => r.quantity.value,
  opened: (r) => (r.opened ? Date.parse(r.opened.at) : null),
  closed: (r) => (r.closed ? Date.parse(r.closed.at) : null),
  entry: (r) => r.entry?.value ?? null,
  exit: (r) => r.exit?.value ?? null,
  pnl: (r) => r.pnl?.value ?? null,
  findings: (r) => r.findings.length,
  strategy: (r) => r.strategy,
  broker: (r) => r.broker,
  execution: (r) => r.execution.join(', '),
  source: (r) => r.sources.join(', '),
  status: (r) => r.status,
};

/** Without a sort, the latest trade comes first, as the API sends them. */
export function sortRows(rows: readonly TradeRow[], sort: Sort | null): TradeRow[] {
  return sort ? sortBy(rows, SORT_BY[sort.column], sort.descending) : [...rows];
}

/** An analysis needs a result, and only a closed trade has one. */
export function canAnalyse(rows: readonly TradeRow[]): boolean {
  return rows.some((r) => r.status === 'Closed');
}
