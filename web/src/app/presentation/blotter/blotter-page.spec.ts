import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { fakes, figure, provideFakes, row, ROWS, trade } from '../../../testing/examples';
import { BlotterStore } from '../../application/blotter.store';
import { Problem } from '../../application/problem';
import { provideIcons } from '../parts/icons';
import { BlotterPage } from './blotter-page';

let f: ReturnType<typeof fakes>;
let made: ComponentFixture<BlotterPage>;
const page = () => made.nativeElement as HTMLElement;
const text = (selector: string) => page().querySelector(selector)?.textContent.replace(/\s+/g, ' ').trim();
const button = (name: string) => [...page().querySelectorAll('button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent).trim().startsWith(name))!;
const show = async () => {
  made = TestBed.createComponent(BlotterPage);
  for (let i = 0; i < 5; i++) await made.whenStable();
};
const open = async (answer: ReturnType<typeof trade>) => {
  f.trades.trade.mockResolvedValue(answer);
  f.address.change({ session: 's1', trade: answer.row.key });
  await show();
};

beforeEach(() => {
  f = fakes();
  TestBed.configureTestingModule({ providers: [...provideFakes(f), provideRouter([]), provideIcons()] });
});

describe('the table', () => {
  it('shows each result with its sign, and a word where there is no result', async () => {
    await show();
    const rows = [...page().querySelectorAll('tr.mat-mdc-row')].map((r) => r.textContent.replace(/\s+/g, ' '));
    expect(rows).toHaveLength(4);
    expect(rows[0]).toContain('+$18.00');
    expect(rows[1]).toMatch(/−\$40\.00.*To review: High slippage \+1/);
    expect(rows[2]).toMatch(/Not closed.*Open.*None/);
    expect(rows[3]).toMatch(/Not recorded.*Unmatched.*Not checked/);
    expect([...page().querySelectorAll('.text-gain, .text-loss')].map((e) => e.className.includes('text-gain'))).toEqual([true, false]);
  });

  it('opens the analysis of a row and closes it again', async () => {
    await show();
    button('Analysis of MSFT').click();
    for (let i = 0; i < 5; i++) await made.whenStable();
    expect([f.address.place().trade, text('tp-trade-panel h2')]).toEqual(['b', 'MSFT Short 100']);
    expect(button('Analysis of MSFT').getAttribute('aria-expanded')).toBe('true');
    button('Close the analysis').click();
    await made.whenStable();
    expect([f.address.place().trade, page().querySelector('tp-trade-panel')]).toEqual([null, null]);
  });

  it('a filter with a choice is in sight, also when its place is under "More filters"', async () => {
    await show();
    const names = () => [...page().querySelectorAll('tp-blotter-toolbar mat-select')].map((x) => x.getAttribute('aria-label'));
    expect(names()).toEqual(['Broker', 'Strategy', 'Execution']);
    TestBed.inject(BlotterStore).showFinding('High slippage');
    await made.whenStable();
    expect(names()).toEqual(['Broker', 'Strategy', 'Execution', 'Findings']);
  });

  it('says why an analysis of the ticked trades is not possible', async () => {
    f.trades.blotter.mockResolvedValue({ pnlLabel: 'Net P&L', rows: [ROWS[2]!, ROWS[3]!], hasDemo: false, problem: null });
    await show();
    const boxes = page().querySelectorAll<HTMLInputElement>('td input[type=checkbox]');
    expect([...boxes].map((b) => b.disabled)).toEqual([false, true]);
    boxes[0]!.click();
    await made.whenStable();
    expect([button('Analyse 1 trade').disabled, page().textContent.includes('Tick at least one closed trade')]).toEqual([true, true]);
  });

  it('offers a first step when it is empty, and a way back when a filter hides everything', async () => {
    await show();
    made.componentInstance['store'].search('zzz');
    await made.whenStable();
    expect(page().textContent).toContain('No trades match these filters.');
    f.trades.blotter.mockResolvedValue({ pnlLabel: 'Net P&L', rows: [], hasDemo: false, problem: null });
    made.componentInstance['store'].reload();
    for (let i = 0; i < 5; i++) await made.whenStable();
    expect(page().textContent).toContain('Add your first trades');
  });

  it('shows a problem with its reason, and the trades when they can be used all the same', async () => {
    f.trades.blotter.mockResolvedValue({ pnlLabel: 'Net P&L', rows: ROWS, hasDemo: true, problem: { code: 'DATA_UNAVAILABLE', message: 'Prices could not be loaded.', reasons: ['Offline'] } });
    await show();
    expect([text('[role=alert]')?.startsWith('Prices could not be loaded.'), page().querySelectorAll('tr.mat-mdc-row').length]).toEqual([true, 4]);
    expect(text('tp-page-head')).toContain('Demo data, not real results');
  });

  it('draws only one page of many trades', async () => {
    f.trades.blotter.mockResolvedValue({ pnlLabel: 'Net P&L', rows: Array.from({ length: 1000 }, (_, i) => row({ key: String(i) })), hasDemo: false, problem: null });
    await show();
    expect([page().querySelectorAll('tr.mat-mdc-row').length, text('.mat-mdc-paginator-range-label')]).toEqual([50, '1 to 50 of 1,000']);
  });
});

describe('the trade at the side', () => {
  it('explains what was found, what is in order, and what was not checked', async () => {
    await open(trade());
    expect(text('tp-trade-panel')).toMatch(/High slippage\. Slippage of 9 bps.*Fill prices\. Within the market prices.*Not checked ?Limits: No limit is set/);
    expect(text('tp-rich-text')).toBe('The fills were 9 bps worse, and more.');
  });

  it('tells what to do about a sell that closes nothing', async () => {
    await open(trade({ row: ROWS[3]!, check: null, analysis: null, advice: 'This sell closes nothing. Enter the purchase as a **Buy**.' }));
    expect(text('tp-trade-panel')).toContain('Enter the purchase as a Buy.');
    expect(button('Close this position')).toBeUndefined();
  });

  it('offers to close an open position, and to delete what was entered by hand', async () => {
    await open(trade({ row: ROWS[2]!, closing: { symbol: 'TSLA', side: 'SELL', quantity: '100', broker: '', strategy: '' }, tickets: [{ id: 't1', entered: '11 Dec 2026 10:45' }] }));
    button('Delete').click();
    await made.whenStable();
    const window = document.querySelector('mat-dialog-container')!;
    expect(window.textContent).toContain('It cannot be undone.');
    expect(f.tickets.delete).not.toHaveBeenCalled();
    [...window.querySelectorAll('button')].find((b) => b.textContent.includes('Delete ticket'))!.click();
    await vi.waitFor(() => expect(f.tickets.delete).toHaveBeenCalledWith('s1', 't1'));
    await vi.waitFor(() => expect(f.address.place().trade).toBeNull());
  });

  it('the Escape key closes an open list first, and then the trade', async () => {
    await open(trade());
    [...page().querySelectorAll<HTMLElement>('[role=tab]')].find((x) => x.textContent.includes('File rows'))!.click();
    for (let i = 0; i < 5; i++) await made.whenStable();
    const list = page().querySelector<HTMLElement>('tp-trade-panel mat-select')!;
    const escape = () => list.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', keyCode: 27, bubbles: true }));
    list.querySelector<HTMLElement>('.mat-mdc-select-trigger')!.click();
    await made.whenStable();
    expect(list.getAttribute('aria-expanded')).toBe('true');
    escape();
    await made.whenStable();
    expect([list.getAttribute('aria-expanded'), f.address.place().trade]).toEqual(['false', trade().row.key]);
    escape();
    expect(f.address.place().trade).toBeNull();
  });

  it('says when a trade of the address is not there any more', async () => {
    f.trades.trade.mockRejectedValue(new Problem('NOT_FOUND', 'This trade is not in the blotter any more.'));
    f.address.change({ session: 's1', trade: 'gone' });
    await show();
    expect(text('tp-trade-panel [role=alert]')).toContain('This trade is not in the blotter any more.');
  });

  it('never uses a text of the API as HTML', async () => {
    const evil = '<img src=x onerror=alert(1)>';
    await open(trade({ headline: evil, row: { ...ROWS[1]!, symbol: evil, pnl: figure(1, evil) } }));
    expect([page().querySelector('img'), page().textContent.includes(evil)]).toEqual([null, true]);
  });
});
