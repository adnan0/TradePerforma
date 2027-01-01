import type { Choice, Figure, Moment } from './figures';
import type { Line } from './trade';

export interface CurveDay {
  /** For example `2026-10-16` */
  readonly day: string;
  readonly text: string;
  /** Closed by the end of this day */
  readonly trades: number;
}

export interface PnlCurve {
  /** The running total after each closed trade, in the order of the exits */
  readonly totals: readonly number[];
  readonly days: readonly CurveDay[];
  /** The highest point, or the lowest one of a drawdown */
  readonly mark: { readonly trade: number; readonly text: string } | null;
  /** The chart for somebody who cannot see it */
  readonly words: string;
}

export interface FindingCount {
  readonly name: string;
  readonly level: 'review' | 'info';
  readonly count: number;
  /** False: it describes several trades together, so no single trade has it in the blotter */
  readonly inBlotter: boolean;
}

export interface GroupBar {
  readonly name: string;
  readonly pnl: Figure;
  readonly trades: string;
}

/** The results of one stored analysis. */
export interface SessionResults {
  readonly runId: string;
  readonly pnlLabel: string;
  readonly total: Figure;
  readonly facts: readonly Choice[];
  readonly curve: PnlCurve;
  readonly review: string;
  readonly findings: readonly FindingCount[];
  readonly figures: readonly Line[];
  readonly strategies: readonly GroupBar[];
  readonly strategiesNote: string;
  readonly isDemo: boolean;
  /** Trades were added after this analysis */
  readonly isOutdated: boolean;
}

export interface ImportItem {
  readonly id: string;
  readonly file: string;
  readonly format: string;
  readonly status: string;
  readonly isStored: boolean;
  readonly accepted: number;
  readonly rejected: number;
  readonly duplicates: number;
  readonly imported: Moment;
  readonly isDemo: boolean;
}

export interface RunSummary {
  readonly id: string;
  readonly started: Moment;
  readonly type: string;
  readonly status: string;
  readonly notices: number;
  /** False: a comparison with a historical event */
  readonly isAnalysis: boolean;
}

export interface Overview {
  readonly results: SessionResults | null;
  /** What is missing before there are results */
  readonly nextStep: 'import' | 'analysis' | null;
  readonly imports: readonly ImportItem[];
  /** Trades that were entered by hand */
  readonly tickets: number;
  readonly runs: readonly RunSummary[];
}

export interface CurveMark {
  /** The first trade of a month or of a day */
  readonly trade: number;
  readonly text: string;
}

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

/** Where the axis of the chart names a month, or a day when all trades are of one month. At most `most` of them. */
export function curveMarks(days: readonly CurveDay[], most: number): CurveMark[] {
  const isOneMonth = new Set(days.map((d) => d.day.slice(0, 7))).size < 2;
  const size = isOneMonth ? 10 : 7;
  const starts = days.flatMap((d, i) => (i === 0 || d.day.slice(0, size) !== days[i - 1]!.day.slice(0, size) ? [{ day: d.day, trade: (days[i - 1]?.trades ?? 0) + 1 }] : []));
  const step = Math.ceil(starts.length / Math.max(1, most));
  const isShort = most < 6 || starts.length > 6;
  const name = (day: string) => {
    const month = MONTHS[Number(day.slice(5, 7)) - 1]!;
    if (isOneMonth) return `${Number(day.slice(8))} ${month.slice(0, 3)}`;
    return day.slice(5, 7) === '01' ? `${month.slice(0, 3)} ${day.slice(0, 4)}` : isShort ? month.slice(0, 3) : month;
  };
  return starts.filter((_, i) => i % step === 0).map((x) => ({ trade: x.trade, text: name(x.day) }));
}

/** The day that a trade was closed on, by its number. */
export function dayOfTrade(days: readonly CurveDay[], trade: number): CurveDay | null {
  return days.find((d) => d.trades >= trade) ?? days.at(-1) ?? null;
}

/** From the line of zero to each value, as parts of 100. */
export function barPlaces(values: readonly number[]): { readonly zero: number; readonly bars: readonly { readonly left: number; readonly width: number }[] } {
  const [low, high] = [Math.min(0, ...values), Math.max(0, ...values)];
  const size = high - low || 1;
  const zero = (Math.abs(low) / size) * 100;
  return { zero, bars: values.map((v) => ({ left: v < 0 ? zero + (v / size) * 100 : zero, width: (Math.abs(v) / size) * 100 })) };
}
