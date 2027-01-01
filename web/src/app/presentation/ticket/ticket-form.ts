import { FormControl, FormGroup, FormRecord } from '@angular/forms';

import type { Algorithm } from '../../domain/session';
import { CLOSING, type LegDraft, needsLimit, needsStop, type OrderType, type Side, type TicketDraft } from '../../domain/ticket';
import type { ClosingTicket } from '../../domain/trade';

const text = (value = '') => new FormControl(value, { nonNullable: true });

export type Execution = 'manual' | 'algorithm';

/** The fields of one order. A setting that the next algorithm has as well keeps its value. */
export function orderForm(algorithms: readonly Algorithm[]) {
  const settings = algorithms.flatMap((a) => a.settings.map((s) => s.name));
  return new FormGroup({
    execution: new FormControl<Execution>('manual', { nonNullable: true }),
    algorithm: text(algorithms[0]?.code),
    settings: new FormRecord(Object.fromEntries(settings.map((name) => [name, text()]))),
    orderType: new FormControl<OrderType>('1', { nonNullable: true }),
    limitPrice: text(),
    stopPrice: text(),
    orderTime: text(),
    price: text(),
    filledAt: text(),
    fees: text(),
    execId: text(),
  });
}
export type OrderForm = ReturnType<typeof orderForm>;

export function ticketForm(algorithms: readonly Algorithm[], closes: ClosingTicket | null) {
  return new FormGroup({
    symbol: text(closes?.symbol),
    side: new FormControl<Side>(closes?.side ?? 'BUY', { nonNullable: true }),
    quantity: text(closes?.quantity),
    broker: text(closes?.broker),
    strategy: text(closes?.strategy),
    entry: orderForm(algorithms),
    isClosed: new FormControl(false, { nonNullable: true }),
    exit: orderForm(algorithms),
    plannedStop: text(),
    plannedTarget: text(),
  });
}
export type TicketForm = ReturnType<typeof ticketForm>;

function readOrder(form: OrderForm): LegDraft {
  const { execution, algorithm, ...rest } = form.getRawValue();
  return { ...rest, algorithm: execution === 'algorithm' ? algorithm : null };
}

export function readForm(form: TicketForm, isClosing: boolean): TicketDraft {
  const { symbol, side, quantity, broker, strategy, isClosed, plannedStop, plannedTarget } = form.getRawValue();
  const plans = !isClosing && side !== 'SELL';
  return {
    symbol, side, quantity, broker, strategy, entry: readOrder(form.controls.entry), exit: plans && isClosed ? readOrder(form.controls.exit) : null,
    plannedStop: plans ? plannedStop : '', plannedTarget: plans ? plannedTarget : '',
  };
}

/** Puts each problem at its field. Its text starts with the name of the field, and before that with `Closing order: ` when it belongs to that one. */
export function markProblems(form: TicketForm, problems: readonly string[], algorithms: readonly Algorithm[]): void {
  const own = problems.filter((p) => !p.startsWith(CLOSING));
  const closing = problems.filter((p) => p.startsWith(CLOSING)).map((p) => p.slice(CLOSING.length));
  const c = form.controls;
  mark(own, [['Symbol', c.symbol], ['Quantity', c.quantity], ['Broker', c.broker], ['Strategy', c.strategy], ['Planned stop', c.plannedStop], ['Planned target', c.plannedTarget]]);
  markOrder(own, c.entry, algorithms);
  markOrder(closing, c.exit, algorithms);
}

function markOrder(problems: readonly string[], form: OrderForm, algorithms: readonly Algorithm[]): void {
  const c = form.controls;
  const settings = c.execution.value === 'algorithm' ? (algorithms.find((a) => a.code === c.algorithm.value)?.settings ?? []) : [];
  mark(problems, [
    ['Fill price', c.price], ['Fill time', c.filledAt], ['Order time', c.orderTime], ['The order time', c.orderTime], ['Fees', c.fees], ['Execution ID', c.execId],
    ...(needsLimit(c.orderType.value) ? ([['Limit price', c.limitPrice], ['A limit order', c.limitPrice]] as const) : []),
    ...(needsStop(c.orderType.value) ? ([['Stop price', c.stopPrice]] as const) : []),
    ...settings.flatMap((s) => (c.settings.controls[s.name] ? [[s.label, c.settings.controls[s.name]!] as const] : [])),
  ]);
}

function mark(problems: readonly string[], fields: readonly (readonly [string, FormControl<string>])[]): void {
  const found = new Map<FormControl<string>, string | undefined>();
  for (const [name, control] of fields) found.set(control, found.get(control) ?? problems.find((p) => p.startsWith(`${name} `)));
  for (const [control, problem] of found) {
    if (problem !== control.errors?.['problem']) control.setErrors(problem ? { problem } : null);
  }
}
