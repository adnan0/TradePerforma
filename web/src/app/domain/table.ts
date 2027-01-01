import { toCsv } from './csv';
import type { Point } from './trade';

/** One column of a plain table. */
export interface TableColumn<T> {
  readonly name: string;
  readonly label: string;
  /** To sort by, and for the CSV file */
  readonly value: (row: T) => string | number | null;
  /** What is shown, when it is not the value itself */
  readonly text?: (row: T) => string;
  /** Stands right, so that the digits are below each other */
  readonly isNumber?: boolean;
  /** Hidden until the user chooses it */
  readonly isExtra?: boolean;
  /** A long text, which may take several lines */
  readonly isLong?: boolean;
  /** A drawing of values that other columns have as well, so it is not in the CSV file */
  readonly isChart?: boolean;
  /** Its heading is only for a screen reader, and nobody sorts by it */
  readonly isSilent?: boolean;
  /** An icon in front of the text */
  readonly mark?: (row: T) => Point['level'] | null;
}

export const cellText = <T>(column: TableColumn<T>, row: T): string => column.text?.(row) ?? shownNumber(column.value(row));
const shownNumber = (x: string | number | null) => (typeof x === 'number' ? x.toLocaleString('en-US') : (x ?? ''));

/** Rows that have every word of the search in one of their columns. */
export function searchRows<T>(rows: readonly T[], columns: readonly TableColumn<T>[], search: string): T[] {
  const words = search.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return [...rows];
  return rows.filter((row) => {
    const text = columns.map((c) => cellText(c, row)).join('\n').toLowerCase();
    return words.every((w) => text.includes(w));
  });
}

/** Rows without a value stand last in both directions. */
export function sortBy<T>(rows: readonly T[], value: (row: T) => string | number | null, descending: boolean): T[] {
  const direction = descending ? -1 : 1;
  return [...rows].sort((a, b) => {
    const [x, y] = [value(a), value(b)];
    if (x === null || y === null) return Number(x === null) - Number(y === null);
    return direction * (typeof x === 'string' ? x.localeCompare(String(y), 'en') : x - Number(y));
  });
}

/** All columns, also those that are hidden. */
export function tableCsv<T>(rows: readonly T[], columns: readonly TableColumn<T>[]): string {
  const saved = columns.filter((c) => !c.isChart);
  return toCsv(saved.map((c) => c.label), rows.map((r) => saved.map((c) => c.value(r))));
}
