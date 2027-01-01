import type { Choice, Moment } from './figures';

export type SettingKind = 'TIME' | 'PERCENT' | 'SHARES' | 'MINUTES' | 'CHOICE' | 'TEXT';

export interface AlgorithmSetting {
  readonly name: string;
  readonly label: string;
  readonly kind: SettingKind;
  readonly required: boolean;
  readonly help: string;
  readonly choices: readonly string[];
}

export interface Algorithm {
  readonly code: string;
  readonly name: string;
  readonly text: string;
  readonly settings: readonly AlgorithmSetting[];
}

/** What a page has to know before it can be shown. */
export interface AppInfo {
  readonly role: 'user' | 'administrator';
  readonly timeZone: string;
  readonly disclaimer: string;
  readonly uploadMaxMb: number;
  readonly historicalEvents: boolean;
  readonly sides: readonly Choice[];
  readonly orderTypes: readonly Choice[];
  readonly algorithms: readonly Algorithm[];
}

/** One set of trades and its results. */
export interface Session {
  readonly id: string;
  readonly name: string;
  /** Simulated, not live, trading */
  readonly isPractice: boolean;
  readonly createdAt: Moment;
}

/** One stored analysis of trades. */
export interface Run {
  readonly id: string;
  readonly startedAt: Moment;
  readonly label: string;
}

/** The session of the address if it exists, otherwise the one that was open last, otherwise the newest. */
export function chooseSession(all: readonly Session[], wanted: string | null, last: string | null): Session | null {
  return all.find((x) => x.id === wanted) ?? all.find((x) => x.id === last) ?? all[0] ?? null;
}
