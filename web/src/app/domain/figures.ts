/** A number to sort by, and the finished text that is shown. The API makes both, so that every website shows the same. */
export interface Figure {
  readonly value: number | null;
  readonly text: string;
}

export interface Moment {
  /** ISO 8601 with its time zone */
  readonly at: string;
  /** For a table, for example `28 Dec 14:35` */
  readonly text: string;
  readonly full: string;
}

export interface Choice {
  readonly code: string;
  readonly name: string;
}

/** For example `1 trade` and `1,250 trades`. */
export function counted(n: number, word = 'trade'): string {
  return `${n.toLocaleString('en-US')} ${word}${n === 1 ? '' : 's'}`;
}

/** A gain is green and a loss is red. Zero is neither. */
export function tone(value: number | null | undefined): 'gain' | 'loss' | '' {
  return !value ? '' : value > 0 ? 'gain' : 'loss';
}
