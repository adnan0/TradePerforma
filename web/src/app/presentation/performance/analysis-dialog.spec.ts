import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { MatDialogRef } from '@angular/material/dialog';
import { Subject } from 'rxjs';

import { analysisChoices, fakes, provideFakes, wordsOf } from '../../../testing/examples';
import { Problem } from '../../application/problem';
import type { AnalysisSelection } from '../../domain/performance';
import { provideIcons } from '../parts/icons';
import { AnalysisDialog } from './analysis-dialog';

let f: ReturnType<typeof fakes>;
let made: ComponentFixture<AnalysisDialog>;
const close = vi.fn();
const keys = new Subject<KeyboardEvent>();
const page = () => made.nativeElement as HTMLElement;
const pause = async (ms = 0) => {
  await new Promise((done) => setTimeout(done, ms));
  await made.whenStable();
};
const counted = () => pause(300);
const button = (name: string) => [...page().querySelectorAll<HTMLButtonElement>('button')].find((b) => wordsOf(b) === name)!;
const type = async (label: string, text: string) => {
  const name = [...page().querySelectorAll('label')].find((l) => l.textContent.trim().startsWith(label))!;
  const input = document.getElementById(name.getAttribute('for')!) as HTMLInputElement;
  input.value = text;
  input.dispatchEvent(new Event('input'));
  input.dispatchEvent(new Event('blur'));
  await made.whenStable();
};
const choose = async (field: number, name: string) => {
  page().querySelectorAll<HTMLElement>('.mat-mdc-select-trigger')[field]!.click();
  await pause();
  [...document.querySelectorAll<HTMLElement>('mat-option')].find((o) => wordsOf(o) === name)!.click();
  document.querySelector<HTMLElement>('.cdk-overlay-backdrop')!.click();
  await pause();
};
const checked = () => f.performance.check.mock.calls.at(-1)![1];
const sent = (): AnalysisSelection => f.performance.start.mock.calls.at(-1)![1];

const open = async (choices = analysisChoices()) => {
  f = fakes();
  f.performance.choices.mockResolvedValue(choices);
  close.mockReset();
  TestBed.configureTestingModule({ providers: [...provideFakes(f), provideIcons(), { provide: MatDialogRef, useValue: { close, keydownEvents: () => keys } }] });
  made = TestBed.createComponent(AnalysisDialog);
  document.body.append(page());
  await vi.waitFor(async () => {
    await made.whenStable();
    expect(f.performance.check).toHaveBeenCalled();
  });
  await pause();
};
afterEach(() => page().remove());

it('starts with all trades and says how many there are', async () => {
  await open();
  expect([...page().querySelectorAll('mat-chip-option')].map((c) => [wordsOf(c), c.classList.contains('mat-mdc-chip-selected')])).toEqual([['orders.fix', true], ['fills.csv', true], ['Trade tickets (2)', true]]);
  expect([...page().querySelectorAll('mat-select')].map(wordsOf)).toEqual(['All 3 symbols', 'All 2 strategies', 'Broker A']);
  expect([...page().querySelectorAll<HTMLInputElement>('tp-day-field input')].map((x) => x.value)).toEqual(['3 Aug 2026', '28 Dec 2026']);
  expect([wordsOf(page().querySelector('[role=status]')), button('Run analysis').disabled]).toEqual(['5 trades match, 1 of them is still open', false]);
  expect(checked()).toMatchObject({ files: null, tickets: true, start: null, end: null, symbols: [] });
});

it('every choice limits the analysis, and the new one is opened', async () => {
  await open();
  page().querySelectorAll<HTMLElement>('mat-chip-option button')[0]!.click();
  await choose(0, 'AMD');
  await choose(1, 'MR-2');
  await type('From', '1 Sep 2026');
  await type('Starting equity', '100,000');
  await type('Loss limit', '250');
  await counted();
  const limits = { files: ['f2'], tickets: true, symbols: ['AMD'], strategies: ['MR-2'], brokers: [], start: '2026-09-01', end: null };
  expect(checked()).toEqual({ ...limits, startingEquity: null, lossLimit: null });
  button('Run analysis').click();
  await pause();
  expect(sent()).toEqual({ ...limits, startingEquity: '100000', lossLimit: '250' });
  expect([close.mock.calls.length, f.address.opened.at(-1)?.page, f.address.place().run]).toEqual([1, '/performance', 'r3']);
});

it('one button takes a limit back', async () => {
  await open();
  await choose(0, 'AMD');
  expect(wordsOf(page().querySelector('mat-select'))).toBe('AMD');
  button('All symbols').click();
  await pause();
  expect([wordsOf(page().querySelector('mat-select')), button('All symbols')]).toEqual(['All 3 symbols', undefined]);
});

it.each([
  ['From', '30 Feb 2026', 'Write a day, for example 11 Dec 2026'],
  ['To', '1 Jan 2027', 'Your trades are from 3 Aug 2026 to 28 Dec 2026'],
  ['Starting equity', 'a lot', 'Must be an amount above 0, for example 100,000'],
  ['Loss limit', '0', 'Must be an amount above 0, for example 250'],
])('an entry that cannot be used is explained: %s', async (field, text, problem) => {
  await open();
  f.performance.check.mockClear();
  await type(field, text);
  await counted();
  expect([wordsOf(page()).includes(problem), button('Run analysis').disabled, f.performance.check.mock.calls.length]).toEqual([true, true, 0]);
});

it('the first day cannot be after the last one', async () => {
  await open();
  await type('From', '1 Dec 2026');
  await type('To', '1 Sep 2026');
  await counted();
  expect([wordsOf(page().querySelector('[role=status]')), button('Run analysis').disabled]).toEqual(['The first day is after the last one', true]);
});

it('without a closed trade there is nothing to start', async () => {
  await open();
  f.performance.check.mockResolvedValue({ trades: 1, closed: 0, text: '1 trade matches, but it is still open' });
  page().querySelectorAll<HTMLElement>('mat-chip-option button')[0]!.click();
  await counted();
  expect([wordsOf(page().querySelector('[role=status]')), button('Run analysis').disabled]).toEqual(['1 trade matches, but it is still open', true]);
});

it('a problem is shown, and the choices stay', async () => {
  await open();
  f.performance.start.mockRejectedValueOnce(new Problem('DATABASE_UNAVAILABLE', 'The database does not answer.'));
  await type('Loss limit', '250');
  button('Run analysis').click();
  await pause();
  expect([wordsOf(page().querySelector('[role=alert]')), close.mock.calls.length, button('Run analysis').disabled]).toEqual(['The database does not answer.', 0, false]);
});

it('the Escape key closes it only as long as nothing was chosen', async () => {
  await open();
  const escape = () => keys.next(new KeyboardEvent('keydown', { key: 'Escape' }));
  escape();
  expect(close).toHaveBeenCalledOnce();
  await type('Loss limit', '250');
  escape();
  expect(close).toHaveBeenCalledOnce();
});

it('fields without a choice are not there', async () => {
  await open(analysisChoices({ strategies: [], brokers: [], tickets: 0 }));
  expect([page().querySelectorAll('mat-select').length, page().querySelectorAll('mat-chip-option').length]).toEqual([1, 2]);
});
