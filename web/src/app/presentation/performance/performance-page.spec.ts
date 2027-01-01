import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import { provideRouter } from '@angular/router';

import { analysed, blotter, fakes, performance, provideFakes, wordsOf } from '../../../testing/examples';
import { BlotterStore } from '../../application/blotter.store';
import { Problem } from '../../application/problem';
import type { Performance } from '../../domain/performance';
import { provideIcons } from '../parts/icons';
import { PerformancePage } from './performance-page';

let f: ReturnType<typeof fakes>;
let made: ComponentFixture<PerformancePage>;
const page = () => made.nativeElement as HTMLElement;
const text = (selector: string) => wordsOf(page().querySelector(selector));
const buttons = () => [...page().querySelectorAll('button')].map((b) => (b.getAttribute('aria-label') ?? wordsOf(b)).trim());
const button = (name: string) => [...page().querySelectorAll('button')].find((b) => (b.getAttribute('aria-label') ?? wordsOf(b)).trim().startsWith(name))!;
const heads = () => [...page().querySelectorAll('th')].map(wordsOf).filter(Boolean);
const lines = () => [...page().querySelectorAll('tr.mat-mdc-row')].map(wordsOf);
const settle = async () => {
  for (let i = 0; i < 6; i++) await made.whenStable();
};
const click = async (name: string) => {
  button(name).click();
  await settle();
};
const show = async (more: Partial<Performance> = {}, place = {}) => {
  f.performance.performance.mockResolvedValue(performance(more));
  f.address.change(place);
  made = TestBed.createComponent(PerformancePage);
  await settle();
};
/** Everything that is not there yet, in the menu with the columns */
const addColumns = async (table: string) => {
  await click(`Columns of ${table}`);
  document.querySelectorAll<HTMLButtonElement>('[role=menuitemcheckbox][aria-checked=false]').forEach((b) => b.click());
  await settle();
};

beforeEach(() => {
  f = fakes();
  TestBed.configureTestingModule({ providers: [...provideFakes(f), provideRouter([]), provideIcons()] });
});

describe('the top of the page', () => {
  it('has the results, the execution quality, and the slippage against the normal range', async () => {
    await show();
    for (const fact of ['4 closed trades', '31 Aug to 2 Oct 2026', 'Net of fees', 'New York time']) expect(page().textContent).toContain(fact);
    expect(text('section[aria-label=Results]')).toMatch(/Net P&L \+\$60\.00 Win rate 50\.0% Largest drawdown \$50\.00 After the peak on 1 Sep/);
    expect(text('section[aria-label="Execution quality"]')).toMatch(/Efficiency 60\.9 With the market trend 68\.1%/);
    const slippage = text('section[aria-label=Slippage]');
    for (const part of ['Within the normal range', 'Your fills were 1.8 bps worse.', 'Covers 3 of 4 closed trades.', 'Arrival slippage of all trades 1.82 bps']) expect(slippage).toContain(part);
    expect(page().querySelector('tp-cost-row')!.getAttribute('aria-label')).toBe('Slippage 1.8 bps. Expected cost 2 bps. Normal range from −3 bps to 5 bps.');
    expect(page().textContent).not.toMatch(/Trades arrived after|Demo data/);
  });

  it('says why there is no comparison, and that there are few trades', async () => {
    await show({ slippage: null, slippageNote: 'Run the analysis again to see them.', fewTrades: 'There are few trades.', isDemo: true });
    expect(text('section[aria-label=Slippage]')).toContain('Run the analysis again to see them.');
    expect([page().querySelector('tp-slippage-range'), page().textContent.includes('There are few trades.'), page().textContent.includes('Demo data')]).toEqual([null, true, true]);
  });

  it('says when trades were added after the analysis, and offers a new one', async () => {
    const open = vi.spyOn(TestBed.inject(MatDialog), 'open').mockReturnValue({} as never);
    await show({ isOutdated: true });
    expect(text('[role=status]')).toMatch(/Trades arrived after this analysis, so these figures do not include them\. New analysis/);
    page().querySelector<HTMLButtonElement>('[role=status] button')!.click();
    expect(open).toHaveBeenCalledOnce();
  });
});

describe('the tabs', () => {
  it('five of them, and the first one has the P&L curve with the drawdown', async () => {
    await show();
    expect([...page().querySelectorAll('[role=tab]')].map(wordsOf)).toEqual(['P&L curve', 'Breakdown', 'Findings 3', 'Trades 3', 'Data and method']);
    expect([...page().querySelectorAll('tp-pnl-curve svg')].map((x) => x.getAttribute('aria-label'))).toEqual(['Cumulative net P&L of 4 closed trades.', 'Drawdown of 4 closed trades.']);
    expect(page().textContent).toContain('Cumulative net P&L');
  });

  it('breakdown: each one has its groups, its notes, and what chance can do', async () => {
    await show({}, { tab: 'breakdown' });
    expect(heads()).toEqual(['Strategy', 'Trades', 'Win rate', 'Net P&L', 'Net P&L as a bar', 'Slippage and the normal range, bps', 'Slippage is', 'Efficiency']);
    expect(lines()[1]).toMatch(/MR-2 2 50\.0% −\$30\.00 To review: Above normal 60\.0/);
    expect(page().querySelectorAll('td tp-cost-row')).toHaveLength(2);
    expect(page().querySelector('tfoot tp-cost-axis')).not.toBeNull();
    for (const note of ['Only trades with an expected cost are compared here.', 'May be only chance. In 75 of 100 cases.', 'Normal range, 9 of 10 ordinary fills']) expect(wordsOf(page())).toContain(note);
    await click('Manual or algorithm');
    expect([f.address.place().view, heads()]).toEqual(['execution_type', ['Manual or algorithm', 'Trades', 'Win rate', 'Average per trade', 'Net P&L', 'Net P&L as a bar', 'Slippage of all trades', 'Efficiency']]);
    await click('Direction');
    expect(heads()).toEqual(['Direction', 'Trades', 'Win rate', 'Average per trade', 'Net P&L', 'Net P&L as a bar']);
    expect([page().textContent.includes('not comparable: Long'), page().querySelector('tfoot')?.textContent.trim() ?? '', page().textContent.includes('only chance')]).toEqual([true, '', false]);
  });

  it('breakdown: the file has every figure and no drawing', async () => {
    await show({}, { tab: 'breakdown', view: 'strategy' });
    await click('Download Net P&L by strategy');
    const [name, content] = f.download.files[0]!;
    expect([name, content.split('\r\n')[0]]).toEqual(['performance-strategy.csv', 'Strategy,Trades,Win rate,Average per trade,Net P&L,Slippage of all trades,Slippage is,Above expected,Efficiency']);
    expect(content.split('\r\n')[1]).toBe('ORB-1,2,50,45,90,1.5,Normal,0.5,60');
  });

  it('findings: by type, a single trade opens in the blotter, and the limits that are not set', async () => {
    await show({}, { tab: 'findings' });
    expect(lines()).toHaveLength(3);
    expect(lines()[0]).toBe('MSFT Short 35 10 Dec 10:00 To review: High slippage Slippage of 9 bps is above the normal range. Analysis');
    expect(page().textContent).toContain('Not checked, because no limit is set: loss limit per trade, allowed trading hours.');
    await click('Possible strategy drift');
    expect([lines().length, lines()[0]!.startsWith('30 trades'), lines()[0]!.includes('Analysis')]).toEqual([1, true, false]);
    await click('All');
    await addColumns('Findings');
    expect(heads()).toEqual(['Trade', 'Opened', 'Finding', 'What was measured', 'Level', 'Strategy', 'Analysis']);
    TestBed.inject(BlotterStore).search('AMD');
    await click('Analysis of MSFT');
    expect([f.address.opened.at(-1)?.page, f.address.place().trade, f.address.place().tab, TestBed.inject(BlotterStore).isFiltered()]).toEqual(['/blotter', 'b', null, false]);
  });

  it('findings: nothing unusual is said in one sentence', async () => {
    await show({ findings: [], notChecked: '' }, { tab: 'findings' });
    expect([page().textContent.includes('Nothing unusual was found.'), page().querySelector('mat-tab-body table'), page().textContent.includes('Not checked')]).toEqual([true, null, false]);
  });

  it('trades: all of them, with every column of the first website', async () => {
    await show({}, { tab: 'trades' });
    expect(lines()[0]).toMatch(/^MSFT Short 100 10 Dec 10:00 −\$40\.00 1\.2 bps 0\.8 bps To review: Above normal 70\.0 Bullish ORB-1 Analysis$/);
    // An open trade has no result, and a trade that was deleted in the blotter has no button
    expect(lines()[2]).toMatch(/^TSLA Long 100 10 Dec 10:00 Open .*Not available .*Not recorded$/);
    await addColumns('Trades');
    expect(heads()).toEqual(['Trade', 'Side', 'Quantity', 'Opened', 'Closed', 'Entry price', 'Exit price', 'Net P&L', 'Slippage', 'Expected', 'Slippage is', 'Efficiency', 'Market trend', 'Strategy', 'Broker', 'Status', 'Analysis']);
    expect(buttons().filter((x) => x.startsWith('Analysis of'))).toEqual(['Analysis of MSFT, 10 Dec 10:00', 'Analysis of AAPL, 10 Dec 10:00']);
  });

  it('data and method: the prices, the notices, the calculation, and the settings', async () => {
    await show({}, { tab: 'data' });
    const all = () => wordsOf(page());
    for (const part of ['Daily prices 3 symbols 9 Feb to 24 Dec 2026 Offline sample Unofficial prices', '8 open trades are listed.', 'The expected cost is calculated in the same way', 'Expected cost from ten US brokers.', 'version 1.2']) expect(all()).toContain(part);
    for (const panel of page().querySelectorAll<HTMLElement>('mat-expansion-panel-header')) panel.click();
    await settle();
    expect(all()).toContain('AAPL Daily prices 2026-02-09 2026-12-24');
    expect(all()).toContain('Sample, min group 10');
  });

  it('a thousand trades have pages', async () => {
    await show({ trades: Array.from({ length: 1000 }, (_, i) => analysed({ key: `k${i}` })) }, { tab: 'trades' });
    expect([lines().length, text('mat-paginator')]).toEqual([50, expect.stringContaining('1 – 50 of 1000')]);
  });
});

describe('when there is nothing to show', () => {
  it('only open trades: no results, but the trades', async () => {
    await show({ results: [], facts: [], curve: null, drawdown: null, trades: [analysed({ status: 'Open', pnl: null })] });
    expect(page().textContent).toContain('No closed trade is in this analysis, and open trades have no result yet. It has 1 trade.');
    expect([...page().querySelectorAll('[role=tab]')].map(wordsOf)).toEqual(['Findings 3', 'Trades 1', 'Data and method']);
  });

  it('no analysis yet: the next step depends on whether there are trades', async () => {
    f.sessions.runs.mockResolvedValue([]);
    await show();
    expect([text('section h2'), buttons().filter((x) => x === 'New analysis').length]).toEqual(['There is no analysis yet', 2]);
    TestBed.resetTestingModule();
    f = fakes();
    TestBed.configureTestingModule({ providers: [...provideFakes(f), provideRouter([]), provideIcons()] });
    f.sessions.runs.mockResolvedValue([]);
    f.trades.blotter.mockResolvedValue(blotter([]));
    await show();
    expect([text('section h2'), wordsOf(page()).includes('Import trades'), buttons().includes('New analysis')]).toEqual(['There are no trades yet', true, false]);
  });

  it('a problem is said, and it can be tried again', async () => {
    f.performance.performance.mockRejectedValueOnce(new Problem('DATABASE_UNAVAILABLE', 'The database does not answer.'));
    made = TestBed.createComponent(PerformancePage);
    await settle();
    expect(text('[role=alert]')).toContain('The database does not answer.');
    await click('Try again');
    expect(text('section[aria-label=Results]')).toContain('+$60.00');
  });
});
