import type { AlgorithmSetting } from './session';
import { readClock, readMoment } from './time';
import type { SourceRecord } from './trade';

export type Side = 'BUY' | 'SELL' | 'SELL_SHORT';
/** FIX tag 40: market, limit, stop, stop limit */
export type OrderType = '1' | '2' | '3' | '4';

/** One order as it stands in the form: everything is text, and an empty text was not given. */
export interface LegDraft {
  readonly price: string;
  readonly filledAt: string;
  readonly orderType: OrderType;
  readonly limitPrice: string;
  readonly stopPrice: string;
  readonly orderTime: string;
  readonly fees: string;
  readonly execId: string;
  /** TargetStrategy (847). Null is a manual order */
  readonly algorithm: string | null;
  readonly settings: Readonly<Record<string, string>>;
}

export interface TicketDraft {
  readonly symbol: string;
  readonly side: Side;
  readonly quantity: string;
  readonly broker: string;
  readonly strategy: string;
  readonly entry: LegDraft;
  /** Set when the position is already closed */
  readonly exit: LegDraft | null;
  readonly plannedStop: string;
  readonly plannedTarget: string;
}

export interface LegEntry {
  readonly price: string | null;
  readonly filledAt: string | null;
  readonly orderType: OrderType;
  readonly limitPrice: string | null;
  readonly stopPrice: string | null;
  readonly orderTime: string | null;
  readonly fees: string | null;
  readonly execId: string;
  readonly algorithm: string | null;
  readonly settings: Readonly<Record<string, string>>;
}

/** What the API gets. Amounts stay text, so that no digit is lost on the way. */
export interface TicketEntry {
  readonly symbol: string;
  readonly side: Side;
  readonly quantity: string | null;
  readonly broker: string;
  readonly strategy: string;
  readonly entry: LegEntry;
  readonly exit: LegEntry | null;
  readonly plannedStop: string | null;
  readonly plannedTarget: string | null;
  readonly reference: string;
}

export interface TicketCheck {
  /** What has to be corrected before the ticket can be saved */
  readonly problems: readonly string[];
  /** The FIX messages, as far as the ticket is filled in */
  readonly messages: readonly SourceRecord[];
}

export const needsLimit = (type: OrderType) => type === '2' || type === '4';
export const needsStop = (type: OrderType) => type === '3' || type === '4';

/** `1,250.50` and `$125.8` are fine. Nothing for a text that is not an amount the API can store. */
export function readAmount(text: string): string | null {
  const plain = text.trim().replace(/^\$/, '').replaceAll(',', '');
  return /^(\d{1,10}(\.\d{0,8})?|\.\d{1,8})$/.test(plain) ? plain.replace(/\.$/, '').replace(/^\./, '0.') : null;
}

function readSetting(setting: AlgorithmSetting, text: string): string {
  if (setting.kind === 'TEXT' || setting.kind === 'CHOICE') return text.trim();
  return (setting.kind === 'TIME' ? readClock(text) : readAmount(text)) ?? '';
}

export type SettingsOf = (algorithm: string) => readonly AlgorithmSetting[];

/** In front of a problem with the order that closes the position */
export const CLOSING = 'Closing order: ';

export interface Unreadable {
  /** The name of the field as the API has it */
  readonly field: string;
  readonly problem: string;
}

/** Entries that are there but cannot be read. `toEntry` leaves them out, so the API cannot know about them, and an optional one would be lost without a word. */
export function unreadable(draft: TicketDraft, settingsOf: SettingsOf): readonly Unreadable[] {
  const found: Unreadable[] = [];
  const look = (field: string, text: string, read: (text: string) => string | null, hint: string) => {
    if (text.trim() && read(text) === null) found.push({ field, problem: `${field} ${hint}` });
  };
  const amount = (field: string, text: string) => look(field, text, readAmount, 'must be a number, for example 125.80');
  const moment = (field: string, text: string) => look(field, text, readMoment, 'needs a date and a time, for example 11 Dec 2026 and 09:35:02');
  amount('Quantity', draft.quantity);
  for (const [name, leg] of [['', draft.entry], [CLOSING, draft.exit]] as const) {
    if (!leg) continue;
    for (const s of leg.algorithm ? settingsOf(leg.algorithm) : []) {
      const text = leg.settings[s.name] ?? '';
      if (s.kind === 'TIME') look(name + s.label, text, readClock, 'must be a time, for example 09:35');
      else if (s.kind !== 'TEXT' && s.kind !== 'CHOICE') amount(name + s.label, text);
    }
    moment(`${name}Order time`, leg.orderTime);
    if (needsLimit(leg.orderType)) amount(`${name}Limit price`, leg.limitPrice);
    if (needsStop(leg.orderType)) amount(`${name}Stop price`, leg.stopPrice);
    moment(`${name}Fill time`, leg.filledAt);
    amount(`${name}Fill price`, leg.price);
    amount(`${name}Fees`, leg.fees);
  }
  amount('Planned stop', draft.plannedStop);
  amount('Planned target', draft.plannedTarget);
  return found;
}

/** What has to be corrected: entries that cannot be read, and what the API found in the others. Each field is named once. */
export function allProblems(own: readonly Unreadable[], found: readonly string[]): readonly string[] {
  return [...own.map((x) => x.problem), ...found.filter((p) => !own.some((x) => p.startsWith(`${x.field} `)))];
}

export function toEntry(draft: TicketDraft, reference: string, settingsOf: SettingsOf): TicketEntry {
  const leg = (x: LegDraft): LegEntry => ({
    price: readAmount(x.price),
    filledAt: readMoment(x.filledAt),
    orderType: x.orderType,
    limitPrice: needsLimit(x.orderType) ? readAmount(x.limitPrice) : null,
    stopPrice: needsStop(x.orderType) ? readAmount(x.stopPrice) : null,
    orderTime: readMoment(x.orderTime),
    fees: readAmount(x.fees),
    execId: x.execId.trim(),
    algorithm: x.algorithm,
    settings: Object.fromEntries((x.algorithm ? settingsOf(x.algorithm) : []).map((s) => [s.name, readSetting(s, x.settings[s.name] ?? '')])),
  });
  const plan = draft.side !== 'SELL';
  return {
    symbol: draft.symbol.trim(),
    side: draft.side,
    quantity: readAmount(draft.quantity),
    broker: draft.broker.trim(),
    strategy: draft.strategy.trim(),
    entry: leg(draft.entry),
    exit: draft.exit && draft.side !== 'SELL' ? leg(draft.exit) : null,
    plannedStop: plan ? readAmount(draft.plannedStop) : null,
    plannedTarget: plan ? readAmount(draft.plannedTarget) : null,
    reference,
  };
}

/** Stands in the messages of the ticket. A ticket that is sent twice has the same one, so it is stored once. */
export function newReference(random: Uint8Array): string {
  return 'TP' + [...random.slice(0, 6)].map((x) => x.toString(16).padStart(2, '0')).join('').toUpperCase();
}

/** The name as the blotter already has it, when only capital and small letters are different. */
export function sameName(typed: string, known: readonly string[]): string | null {
  const text = typed.trim();
  return !text || known.includes(text) ? null : (known.find((x) => x.toLowerCase() === text.toLowerCase()) ?? null);
}
