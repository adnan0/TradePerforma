import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { Subject } from 'rxjs';

import { fakes, provideFakes } from '../../../testing/examples';
import { Problem } from '../../application/problem';
import { SessionStore } from '../../application/session.store';
import type { TicketEntry } from '../../domain/ticket';
import type { ClosingTicket } from '../../domain/trade';
import { provideIcons } from '../parts/icons';
import { TicketDialog } from './ticket-dialog';

let f: ReturnType<typeof fakes>;
let made: ComponentFixture<TicketDialog>;
const close = vi.fn();
const keys = new Subject<KeyboardEvent>();
const page = () => made.nativeElement as HTMLElement;
const pause = async (ms = 0) => {
  await new Promise((done) => setTimeout(done, ms));
  await made.whenStable();
};
const field = (label: string, number = 0) => {
  const named = [...page().querySelectorAll('label')].filter((l) => l.textContent.trim() === label).map((l) => document.getElementById(l.getAttribute('for')!) as HTMLInputElement);
  return (named[number] ?? page().querySelectorAll<HTMLInputElement>(`input[aria-label="${label}"]`)[number])!;
};
const type = async (label: string, text: string, number = 0) => {
  const input = field(label, number);
  input.value = text;
  input.dispatchEvent(new Event('input'));
  input.dispatchEvent(new Event('blur'));
  await made.whenStable();
};
const press = async (name: string) => {
  [...page().querySelectorAll<HTMLButtonElement>('button')].find((b) => b.textContent.trim() === name)!.click();
  await pause();
};
const sent = () => (f.tickets.save.mock.calls.at(-1) as unknown as [string, TicketEntry, boolean])[1];

const open = async (closes: ClosingTicket | null = null) => {
  f = fakes();
  close.mockReset();
  TestBed.configureTestingModule({
    providers: [...provideFakes(f), provideIcons(), { provide: MatDialogRef, useValue: { close, keydownEvents: () => keys } }, { provide: MAT_DIALOG_DATA, useValue: { closes, brokers: ['DemoBroker A', 'Not recorded'], strategies: ['ORB-1'] } }],
  });
  const session = TestBed.inject(SessionStore);
  await vi.waitFor(() => {
    TestBed.tick();
    expect(session.info()).not.toBeNull();
  });
  made = TestBed.createComponent(TicketDialog);
  document.body.append(page());
  await pause();
};
afterEach(() => page().remove());

const fillIn = async () => {
  await type('Symbol', 'nvda');
  await type('Quantity', '1,000');
  await type('Fill time, date', '11 Dec 2026');
  await type('Fill time, time', '10:42:05');
  await type('Fill price', '125.7637');
};

it('a trade is sent as it was typed, and its window closes', async () => {
  await open();
  await fillIn();
  await press('Save and analyse');
  const entry = sent();
  expect([entry.symbol, entry.side, entry.quantity, entry.entry.price, entry.entry.filledAt, entry.entry.algorithm, entry.exit]).toEqual(['nvda', 'BUY', '1000', '125.7637', '2026-12-11T10:42:05', null, null]);
  expect(close).toHaveBeenCalledWith('new-trade');
});

it('the FIX messages follow what is typed', async () => {
  await open();
  await type('Symbol', 'nvda');
  await pause(300);
  expect((f.tickets.check.mock.calls.at(-1) as unknown as [TicketEntry])[0].symbol).toBe('nvda');
  expect(page().querySelector('tp-record-fields')?.textContent).toContain('NVDA');
});

it('a date that cannot be read is reported at its field and is never lost', async () => {
  await open();
  await fillIn();
  await type('Order time, date', '31 feb');
  await pause(300);
  expect(page().querySelector('tp-moment-field[aria-label="Order time"]')!.textContent).toContain('Order time needs a date and a time');
  await press('Save and analyse');
  expect([f.tickets.save.mock.calls.length, close.mock.calls.length]).toEqual([0, 0]);
  await type('Order time, date', '12/11/2026');
  await type('Order time, time', '9:35');
  await pause(300);
  await press('Save and analyse');
  expect([sent().entry.orderTime, field('Order time, time').value]).toEqual(['2026-12-11T09:35', '09:35']);
});

it('each problem of the API stands at its field, and the order says which one', async () => {
  await open();
  page().querySelector<HTMLButtonElement>('mat-slide-toggle button')!.click();
  await pause();
  f.tickets.check.mockResolvedValue({ problems: ['Symbol is missing', 'Closing order: Fill price must be above zero'], messages: [] });
  await type('Fill price', '0', 1);
  await pause(300);
  await press('Save and analyse');
  const problem = (input: HTMLInputElement) => input.closest('mat-form-field')!.querySelector('mat-error')?.textContent.trim() ?? null;
  expect([problem(field('Symbol')), problem(field('Fill price', 0)), problem(field('Fill price', 1))]).toEqual(['Symbol is missing', null, 'Fill price must be above zero']);
  expect(page().querySelector('[role=alert]')!.textContent).toContain('Closing order: Fill price must be above zero');
});

it('only the fields of the chosen algorithm are shown, and the closing order starts with the same one', async () => {
  await open();
  await press('Algorithm');
  expect(page().textContent).toContain('Max % of volume');
  page().querySelector<HTMLButtonElement>('mat-slide-toggle button')!.click();
  await pause();
  expect([...page().querySelectorAll('tp-order-fields')].map((x) => x.textContent.includes('Max % of volume'))).toEqual([true, true]);
  await fillIn();
  await type('Max % of volume', '10');
  await press('Save and analyse');
  expect([sent().entry.algorithm, sent().entry.settings, sent().exit?.algorithm]).toEqual(['1', { StartTime: '', MaxPercent: '10' }, '1']);
});

it('a sell has no plan and no closing order', async () => {
  await open();
  await press('Sell');
  expect([page().querySelector('mat-slide-toggle'), page().textContent.includes('Planned stop')]).toEqual([null, false]);
});

it('a closing order starts with what is known, and has one side only', async () => {
  await open({ symbol: 'TSLA', side: 'SELL', quantity: '100', broker: 'DemoBroker A', strategy: 'ORB-1' });
  expect([field('Symbol').value, field('Quantity').value, field('Broker').value]).toEqual(['TSLA', '100', 'DemoBroker A']);
  expect([...page().querySelectorAll('[aria-labelledby=ticket-side] button')].map((b) => b.textContent.trim())).toEqual(['Sell']);
  expect(page().querySelector('h2')!.textContent).toBe('Close this position');
});

it('a fill that is there already is stored only after the question was answered', async () => {
  await open();
  await fillIn();
  f.tickets.save.mockRejectedValueOnce(new Problem('REPEAT_IMPORT', 'There already'));
  await press('Save and analyse');
  const save = [...page().querySelectorAll('button')].find((b) => b.textContent.trim() === 'Save and analyse')!;
  expect([close.mock.calls.length, save.disabled, page().textContent.includes('This is a separate fill. Save it as well.')]).toEqual([0, true, true]);
  page().querySelector<HTMLInputElement>('mat-checkbox input')!.click();
  await pause();
  await press('Save and analyse');
  expect([(f.tickets.save.mock.calls.at(-1) as unknown[])[2], close.mock.calls]).toEqual([true, [['new-trade']]]);
});

it('a broker that is written differently is pointed out', async () => {
  await open();
  await type('Broker', 'demobroker a');
  expect(page().textContent).toContain('The blotter already has this name as DemoBroker A.');
});

it('the Escape key closes an untouched ticket only', async () => {
  await open();
  const escape = () => keys.next(new KeyboardEvent('keydown', { key: 'Escape' }));
  escape();
  expect(close).toHaveBeenCalledTimes(1);
  await type('Symbol', 'nvda');
  escape();
  expect(close).toHaveBeenCalledTimes(1);
});
