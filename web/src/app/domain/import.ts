import { counted, type Figure } from './figures';
import type { Notice, Point } from './trade';

/** What one row of a file describes. */
export type RowKind = 'EXECUTION' | 'ROUND_TRIP';

export interface FileField {
  readonly name: string;
  readonly label: string;
  readonly required: boolean;
  /** The column that probably holds it */
  readonly column: string | null;
  /** More than one column fits, so the user has to choose */
  readonly options: readonly string[];
}

export interface FileContent {
  readonly rows: number;
  readonly columns: readonly string[];
  readonly profile: RowKind;
  /** When the file itself says it */
  readonly timeZone: string | null;
  readonly fields: readonly FileField[];
  readonly firstRows: readonly Readonly<Record<string, string>>[];
}

/** How the rows are read. */
export interface FileRules {
  readonly profile: RowKind;
  readonly mapping: Readonly<Record<string, string>>;
  readonly timeZone: string | null;
  readonly dateFormat: string | null;
  readonly sellMayOpenShort: boolean;
}

/** What the user decided after the check. */
export interface ImportChoices {
  /** Possible duplicates that are separate fills, by their row */
  readonly acceptRows: readonly number[];
  readonly confirmRepeat: boolean;
  readonly isDemo: boolean;
}

export interface RejectedRow {
  readonly row: number;
  readonly field: string;
  readonly value: string;
  readonly reason: string;
  readonly code: string;
  readonly title: string;
  readonly text: string;
}

export interface AcceptedRow {
  readonly time: string;
  readonly symbol: string;
  readonly side: string;
  readonly quantity: Figure;
  readonly price: Figure;
  readonly fees: Figure;
  readonly session: string;
  readonly broker: string;
  readonly strategy: string;
}

export interface FileCheck {
  readonly accepted: number;
  readonly rejected: number;
  readonly duplicates: number;
  readonly candidates: readonly number[];
  readonly firstRows: readonly AcceptedRow[];
  readonly rejectedRows: readonly RejectedRow[];
  readonly feesMissing: boolean;
  readonly isRepeat: boolean;
}

export interface FixOrder {
  readonly order: string;
  readonly symbol: string;
  readonly side: string;
  readonly status: string;
  readonly ordered: Figure;
  readonly filled: Figure;
  readonly averagePrice: Figure;
  readonly fills: number;
  readonly sent: string;
  readonly notes: string;
}

export interface FixLine {
  readonly number: number;
  readonly type: string;
  readonly result: string;
  readonly reason: string;
  readonly order: string;
}

export interface FixCheck {
  readonly summary: string;
  readonly messages: number;
  readonly valid: number;
  readonly rejected: number;
  readonly repeats: number;
  readonly notUsed: readonly Point[];
  readonly orders: readonly FixOrder[];
  readonly lines: readonly FixLine[];
  readonly warnings: readonly string[];
  readonly isRepeat: boolean;
}

export interface ImportCounts {
  readonly id: string;
  readonly accepted: number;
  readonly rejected: number;
  readonly duplicates: number;
}

/** An import that is stored. */
export interface ImportResult {
  readonly id: string;
  readonly file: string;
  readonly text: string;
}

export interface NewFinding {
  /** Of its trade in the blotter */
  readonly key: string;
  readonly symbol: string;
  readonly opened: { readonly at: string; readonly text: string };
  readonly name: string;
  readonly level: 'review' | 'info';
  readonly text: string;
}

export interface NewFindings {
  readonly summary: string;
  readonly missingPrices: string;
  readonly findings: readonly NewFinding[];
  readonly problem: Notice | null;
}

/** For times without an offset. */
export const TIME_ZONES = ['America/New_York', 'UTC', 'America/Chicago', 'America/Los_Angeles', 'Europe/London', 'Asia/Karachi'] as const;

/** Shown at once beside the required ones. The others follow on request. */
const USUAL = new Set(['fees', 'broker', 'strategy_id', 'order_time', 'execution_type']);

/** Why a file is not even sent, or null. */
export function fileProblem(file: { readonly name: string; readonly size: number }, maxMb: number): string | null {
  if (file.size === 0) return `${file.name} is empty.`;
  return file.size > maxMb * 1024 * 1024 ? `${file.name} is larger than ${maxMb} MB. Split it into smaller files.` : null;
}

export const isDemoFile = (name: string) => name.startsWith('demo_');

export const suggestedColumns = (fields: readonly FileField[]): Record<string, string> => Object.fromEntries(fields.flatMap((f) => (f.column ? [[f.name, f.column]] : [])));

/** Required fields without a column. Without them no row can be read. */
export const missingFields = (fields: readonly FileField[], columns: Readonly<Record<string, string>>) => fields.filter((f) => f.required && !columns[f.name]);

export const usualFields = (fields: readonly FileField[]) => fields.filter((f) => f.required || USUAL.has(f.name) || f.options.length > 0);

/** For example `7 rows, 17 columns. Every column was recognised.` */
export function fileSummary(content: FileContent): string {
  const used = new Set(content.fields.flatMap((f) => (f.column ? [f.column] : [])));
  const others = content.columns.filter((c) => !used.has(c)).length;
  const known = others === 0 ? 'Every column was recognised.' : `${counted(content.columns.length - others, 'column')} recognised, ${others.toLocaleString('en-US')} not.`;
  return `${counted(content.rows, 'row')}, ${counted(content.columns.length, 'column')}. ${known}`;
}

/** All rows that will be stored: those without a question, and the possible duplicates that the user wants to keep. */
export const rowsToImport = (check: FileCheck | null, choices: ImportChoices) => (check ? check.accepted + choices.acceptRows.length : 0);

export const canImport = (check: FileCheck | null, choices: ImportChoices) => rowsToImport(check, choices) > 0 && (!check?.isRepeat || choices.confirmRepeat);

/** For example `Imported 2 rows. 4 were rejected and 1 was a duplicate.` */
export function importedText({ accepted, rejected, duplicates }: ImportCounts): string {
  const was = (n: number, one: string, more: string) => `${n.toLocaleString('en-US')} ${n === 1 ? one : more}`;
  const others = [...(rejected ? [was(rejected, 'was rejected', 'were rejected')] : []), ...(duplicates ? [was(duplicates, 'was a duplicate', 'were duplicates')] : [])];
  return [`Imported ${counted(accepted, 'row')}.`, ...(others.length ? [`${others.join(' and ')}.`] : [])].join(' ');
}

/** The times have no offset, and nobody said where they come from. */
export const needsTimeZone = (check: FileCheck | null, timeZone: string | null) => !timeZone && !!check?.rejectedRows.some((r) => r.code === 'AMBIGUOUS_TIME');
