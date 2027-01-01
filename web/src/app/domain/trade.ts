import type { Choice, Figure, Moment } from './figures';
import type { Side } from './ticket';

export type TradeStatus = 'Closed' | 'Open' | 'Unmatched';

export interface FindingName {
  readonly name: string;
  readonly level: 'review' | 'info';
}

/** One line of the blotter: a trade, or a sell that closes nothing. */
export interface TradeRow {
  /** The fill that opened the trade */
  readonly key: string;
  readonly symbol: string;
  readonly side: string;
  readonly status: TradeStatus;
  readonly quantity: Figure;
  readonly opened: Moment | null;
  readonly closed: Moment | null;
  readonly entry: Figure | null;
  readonly exit: Figure | null;
  readonly pnl: Figure | null;
  readonly findings: readonly FindingName[];
  readonly check: 'checked' | 'prices-missing' | 'not-checked';
  readonly execution: readonly string[];
  readonly executionFilter: readonly string[];
  readonly sources: readonly string[];
  readonly broker: string | null;
  readonly strategy: string | null;
  readonly isDemo: boolean;
}

/** Something did not work, but the rest can be used. */
export interface Notice {
  readonly code: string;
  readonly message: string;
  readonly reasons: readonly string[];
}

export interface Blotter {
  readonly pnlLabel: string;
  readonly rows: readonly TradeRow[];
  readonly hasDemo: boolean;
  readonly problem: Notice | null;
}

export interface Point {
  readonly title: string;
  readonly text: string;
  readonly level: 'review' | 'info' | 'ok' | 'skipped';
}

export interface Check {
  readonly points: readonly Point[];
  readonly nothingFound: string | null;
  readonly skipped: readonly Point[];
  readonly together: readonly Point[];
  readonly again: string | null;
}

export interface Line {
  readonly label: string;
  readonly value: Figure;
  readonly note: string;
  readonly meaning: string;
  readonly signed: boolean;
}

export interface PricePoint {
  /** Of the day, as a number for the axis */
  readonly minute: number;
  readonly time: string;
  readonly close: number;
  readonly high: number;
  readonly low: number;
}

export interface FillMark {
  readonly minute: number;
  readonly time: string;
  readonly price: number;
  readonly priceText: string;
  readonly quantity: string;
  readonly side: string;
  /** `Entry` or `Exit`. Only the first fill of each kind is named */
  readonly label: string;
}

export interface PriceDay {
  readonly day: string;
  readonly points: readonly PricePoint[];
  readonly fills: readonly FillMark[];
}

/** Slippage beside what is normal for the same orders, in bps. */
export interface CostRange {
  readonly verdict: 'above' | 'normal' | 'below';
  readonly label: string;
  readonly slippage: Figure;
  readonly expected: Figure;
  readonly low: Figure;
  readonly high: Figure;
}

export interface Slippage extends CostRange {
  /** The figures stand between two stars on each side */
  readonly text: string;
  readonly notes: readonly string[];
}

export interface TradeAnalysis {
  readonly charts: readonly PriceDay[];
  readonly chartNote: string;
  readonly result: readonly Line[];
  readonly slippage: Slippage | null;
  readonly slippageNote: string;
  readonly scores: readonly Line[];
  readonly measures: readonly Line[];
  readonly timingNote: string;
  readonly market: readonly Line[];
  readonly warnings: readonly string[];
}

export interface FillLine {
  readonly time: string;
  readonly side: string;
  readonly quantity: string;
  readonly price: string;
  readonly fees: string;
  readonly limitPrice: string;
  readonly orderTime: string;
  readonly execId: string;
}

/** What is known already about the order that closes an open position. */
export interface ClosingTicket {
  readonly symbol: string;
  readonly side: Side;
  readonly quantity: string;
  readonly broker: string;
  readonly strategy: string;
}

export interface Trade {
  readonly row: TradeRow;
  readonly pnlLabel: string;
  readonly headline: string;
  readonly check: Check | null;
  readonly advice: string | null;
  readonly analysis: TradeAnalysis | null;
  readonly problem: Notice | null;
  readonly fills: readonly FillLine[];
  readonly details: readonly Choice[];
  readonly algorithms: readonly { readonly title: string; readonly settings: readonly Choice[] }[];
  readonly recordsLabel: 'FIX messages' | 'File rows';
  readonly tickets: readonly { readonly id: string; readonly entered: string }[];
  readonly closing: ClosingTicket | null;
}

export interface RecordField {
  readonly tag: string;
  readonly name: string;
  readonly value: string;
  readonly meaning: string;
  /** False: technical, for example a message number */
  readonly main: boolean;
}

/** A FIX message, or a row of a file, as it came in. */
export interface SourceRecord {
  readonly title: string;
  readonly time: string;
  readonly fields: readonly RecordField[];
}

/** Parts of a text, for example `cost **5 bps** more`. Every second one was between two stars and is shown in bold. */
export function textParts(text: string): { readonly text: string; readonly strong: boolean }[] {
  return text
    .split('**')
    .map((part, i) => ({ text: part, strong: i % 2 === 1 }))
    .filter((part) => part.text !== '');
}
