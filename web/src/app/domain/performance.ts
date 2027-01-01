import type { Choice, Figure, Moment } from './figures';
import type { PnlCurve } from './overview';
import { linear, ticks } from './scale';
import type { CostRange, Line, Slippage, TradeStatus } from './trade';

export interface GroupLine {
  readonly name: string;
  readonly trades: number;
  readonly winRate: Figure;
  /** Of one trade */
  readonly average: Figure;
  readonly pnl: Figure;
  /** Of all trades. That in `cost` is only of those with an expected cost */
  readonly slippage: Figure;
  readonly excess: Figure;
  readonly efficiency: Figure;
  readonly cost: CostRange | null;
}

export interface Breakdown {
  readonly code: string;
  readonly name: string;
  readonly groups: readonly GroupLine[];
  readonly notes: readonly string[];
  readonly chance: { readonly title: string; readonly text: string; readonly mayBeChance: boolean } | null;
}

export interface FindingLine {
  /** Of its trade in the blotter. Null: it describes several trades, or its trade was deleted */
  readonly key: string | null;
  /** The symbol, or how many trades */
  readonly trade: string;
  readonly about: string;
  readonly opened: Moment;
  readonly name: string;
  readonly level: 'review' | 'info';
  readonly text: string;
  readonly strategy: string | null;
}

export interface AnalysedTrade {
  readonly key: string | null;
  readonly symbol: string;
  readonly side: string;
  readonly status: TradeStatus;
  readonly quantity: Figure;
  readonly opened: Moment;
  readonly closed: Moment | null;
  readonly entry: Figure;
  readonly exit: Figure | null;
  readonly pnl: Figure | null;
  readonly slippage: Figure;
  readonly expected: Figure;
  readonly verdict: CostRange['verdict'] | null;
  readonly verdictText: string;
  readonly efficiency: Figure;
  readonly trend: string;
  readonly strategy: string | null;
  readonly broker: string | null;
}

/** Prices of one kind from one place, for all symbols together. */
export interface PriceGroup {
  readonly prices: string;
  readonly symbols: string;
  readonly period: string;
  readonly provider: string;
  readonly coverage: string;
}

export interface PriceSeries {
  readonly symbol: string;
  readonly prices: string;
  readonly start: string;
  readonly end: string;
  readonly provider: string;
  readonly adjustment: string;
  readonly dataset: string;
  readonly coverage: string;
  readonly notes: string;
}

/** One stored analysis with everything that its page shows. */
export interface Performance {
  readonly runId: string;
  readonly pnlLabel: string;
  readonly facts: readonly string[];
  /** Empty when there are enough */
  readonly fewTrades: string;
  readonly isDemo: boolean;
  /** Trades were added after this analysis */
  readonly isOutdated: boolean;
  /** Empty when no trade is closed */
  readonly results: readonly Line[];
  readonly quality: readonly Line[];
  readonly qualityNote: string;
  /** The slippage of all trades */
  readonly arrival: Line;
  readonly slippage: Slippage | null;
  /** Why there is no comparison */
  readonly slippageNote: string;
  readonly curve: PnlCurve | null;
  readonly drawdown: PnlCurve | null;
  readonly breakdowns: readonly Breakdown[];
  readonly findings: readonly FindingLine[];
  readonly nothingFound: string;
  readonly notChecked: string;
  readonly trades: readonly AnalysedTrade[];
  readonly prices: readonly PriceGroup[];
  readonly series: readonly PriceSeries[];
  readonly notices: readonly string[];
  readonly method: readonly string[];
  readonly version: string;
  readonly settings: readonly Choice[];
}

export interface SourceItem {
  readonly id: string;
  readonly file: string;
  readonly accepted: number;
}

/** What a new analysis can be limited to. */
export interface AnalysisChoices {
  readonly files: readonly SourceItem[];
  /** Trades that were entered by hand */
  readonly tickets: number;
  readonly symbols: readonly string[];
  readonly strategies: readonly string[];
  readonly brokers: readonly string[];
  /** For example `2026-08-03` */
  readonly firstDay: string | null;
  readonly lastDay: string | null;
}

/** An empty list and null let everything through. */
export interface AnalysisSelection {
  readonly files: readonly string[] | null;
  readonly tickets: boolean;
  readonly start: string | null;
  readonly end: string | null;
  readonly symbols: readonly string[];
  readonly strategies: readonly string[];
  readonly brokers: readonly string[];
  readonly startingEquity: string | null;
  readonly lossLimit: string | null;
}

export interface AnalysisMatch {
  readonly trades: number;
  readonly closed: number;
  readonly text: string;
}

// ---- the tabs
export type Tab = 'curve' | 'breakdown' | 'findings' | 'trades' | 'data';

/** Without a closed trade there is no result to draw or to compare. */
export const tabsOf = (p: Performance): readonly Tab[] => (p.curve ? ['curve', 'breakdown', 'findings', 'trades', 'data'] : ['findings', 'trades', 'data']);

// ---- slippage and its normal range
export interface CostPlace {
  readonly zero: number;
  readonly low: number;
  readonly high: number;
  readonly expected: number;
  readonly slippage: number;
}

export interface CostScale {
  /** In the order of the costs, as parts of 100 */
  readonly places: readonly (CostPlace | null)[];
  readonly ticks: readonly { readonly place: number; readonly text: string }[];
}

/** All of them on one scale, so that they can be compared. */
export function costScale(costs: readonly (CostRange | null)[], count = 5): CostScale {
  const values = costs.map((c) => c && { zero: 0, low: c.low.value ?? 0, high: c.high.value ?? 0, expected: c.expected.value ?? 0, slippage: c.slippage.value ?? 0 });
  const all = [0, ...values.flatMap((v) => (v ? Object.values(v) : []))];
  const [min, max] = [Math.min(...all), Math.max(...all)];
  const space = (max - min || 1) * 0.08;
  const place = linear([min - space, max + space], [0, 100]);
  return {
    places: values.map((v) => v && { zero: place(0), low: place(v.low), high: place(v.high), expected: place(v.expected), slippage: place(v.slippage) }),
    // The text of a mark at the very edge would be cut off
    ticks: ticks(min - space, max + space, count)
      .map((x) => ({ place: place(x), text: String(x).replace('-', '−') }))
      .filter((x) => x.place > 3 && x.place < 97),
  };
}

// ---- findings by type
const NAMED = 4; // So many types have a button of their own
export const OTHER = 'other';

export interface FindingKind {
  /** The name of the type, `other`, or nothing for all */
  readonly code: string;
  readonly name: string;
  readonly count: number;
}

function countKinds(findings: readonly FindingLine[]): [string, number][] {
  const counts = new Map<string, number>();
  for (const f of findings) counts.set(f.name, (counts.get(f.name) ?? 0) + 1);
  return [...counts].sort((a, b) => b[1] - a[1]);
}

/** The most frequent types, and the rest together. A single rest has its own name. */
export function findingKinds(findings: readonly FindingLine[]): FindingKind[] {
  const kinds = countKinds(findings);
  const named = kinds.length <= NAMED + 1 ? kinds.length : NAMED;
  const rest = kinds.slice(named).reduce((sum, [, n]) => sum + n, 0);
  return [
    { code: '', name: 'All', count: findings.length },
    ...kinds.slice(0, named).map(([name, count]) => ({ code: name, name, count })),
    ...(rest ? [{ code: OTHER, name: 'Other', count: rest }] : []),
  ];
}

export function findingsOfKind(findings: readonly FindingLine[], code: string): readonly FindingLine[] {
  if (!code) return findings;
  const named = new Set(findingKinds(findings).map((k) => k.code));
  return findings.filter((f) => (code === OTHER ? !named.has(f.name) : f.name === code));
}

// ---- a new analysis
/** The name of all trades that were entered by hand, among the chosen files */
export const TICKETS = 'tickets';

export interface SelectionDraft {
  /** IDs of files, and `tickets` */
  readonly sources: readonly string[];
  readonly symbols: readonly string[];
  readonly strategies: readonly string[];
  readonly brokers: readonly string[];
  readonly start: string | null;
  readonly end: string | null;
  readonly startingEquity: string | null;
  readonly lossLimit: string | null;
}

export const allSources = (c: AnalysisChoices): string[] => [...c.files.map((f) => f.id), ...(c.tickets ? [TICKETS] : [])];

/** What lets everything through is left out, so that an analysis of all trades is stored as one. */
export function selectionOf(draft: SelectionDraft, choices: AnalysisChoices): AnalysisSelection {
  const { sources, ...rest } = draft;
  const files = choices.files.map((f) => f.id).filter((id) => sources.includes(id));
  return {
    ...rest,
    files: files.length === choices.files.length ? null : files,
    tickets: sources.includes(TICKETS),
    start: draft.start === choices.firstDay ? null : draft.start,
    end: draft.end === choices.lastDay ? null : draft.end,
  };
}

/** What stands in a field for several choices: `All 67 symbols`, `AAPL, MSFT`, or `5 symbols`. */
export function choiceText(chosen: readonly string[], all: readonly string[], words: string): string {
  if (!chosen.length) return all.length === 1 ? all[0]! : `All ${all.length.toLocaleString('en-US')} ${words}`;
  return chosen.length <= 2 ? chosen.join(', ') : `${chosen.length.toLocaleString('en-US')} ${words}`;
}
