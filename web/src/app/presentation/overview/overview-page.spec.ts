import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { fakes, overview, provideFakes, results, wordsOf } from '../../../testing/examples';
import { BlotterStore } from '../../application/blotter.store';
import { Problem } from '../../application/problem';
import { provideIcons } from '../parts/icons';
import { OverviewPage } from './overview-page';

let f: ReturnType<typeof fakes>;
let made: ComponentFixture<OverviewPage>;
const page = () => made.nativeElement as HTMLElement;
const text = (selector: string) => wordsOf(page().querySelector(selector));
const button = (name: string) => [...page().querySelectorAll('button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent).trim().startsWith(name))!;
const settle = async () => {
  for (let i = 0; i < 6; i++) await made.whenStable();
};
const show = async (answer = overview()) => {
  f.overview.overview.mockResolvedValue(answer);
  made = TestBed.createComponent(OverviewPage);
  await settle();
};

beforeEach(() => {
  f = fakes();
  TestBed.configureTestingModule({ providers: [...provideFakes(f), provideRouter([]), provideIcons()] });
});

it('shows the result, the main figures, and the strategies with their signs', async () => {
  await show();
  const result = text('section[aria-label=Result]');
  expect(result).toMatch(/Net P&L \+\$60\.00 Closed trades ?4 ?Fees ?\$2\.00/);
  expect(result).toContain('2 of 5 trades have findings.');
  const figures = text('section[aria-label="Main figures"]');
  expect(figures).toMatch(/Win rate .*50% 2 of 4 trades/);
  expect(figures).toMatch(/Average per trade .*\+\$15\.00/);
  const strategies = text('section[aria-label="Strategies and questions"]');
  expect(strategies).toMatch(/ORB-1.*\+\$90\.00.*MR-2.*−\$30\.00/);
  expect(strategies).toContain('Chance can explain this.');
  expect(page().querySelector('tp-pnl-curve svg')!.getAttribute('aria-label')).toBe('Cumulative net P&L of 4 closed trades.');
  expect(page().textContent).not.toContain('Trades arrived after this analysis');
});

it('a finding opens its trades in the blotter, and one that describes several trades together is no button', async () => {
  await show();
  const findings = [...page().querySelectorAll('section[aria-label=Result] li')];
  expect(findings.map((x) => [wordsOf(x), !!x.querySelector('button')])).toEqual([['To review: High slippage 2', true], ['Information: Possible strategy drift 1', false]]);
  findings[0]!.querySelector('button')!.click();
  await settle();
  expect([f.address.opened.at(-1)?.page, TestBed.inject(BlotterStore).isFiltered()]).toEqual(['/blotter', true]);
});

it('lists the imports with their counts, the trades entered by hand, and the analyses', async () => {
  await show();
  const [imports, runs] = [...page().querySelectorAll('tp-data-table')].map(wordsOf);
  expect(imports).toContain('2 trade tickets entered by hand');
  expect(imports).toMatch(/fills\.csv CSV .*Imported 1,104 1 0 30 Dec 00:49/);
  expect(runs).toMatch(/Run r2 .*Run r1 .*Run e1 Event comparison/);
  // The one on the screen and a comparison have no button
  const open = [...page().querySelectorAll<HTMLButtonElement>('td button')];
  expect(open.map((b) => b.getAttribute('aria-label'))).toEqual(['Open the analysis of Run r1']);
  open[0]!.click();
  await settle();
  expect([f.address.place().run, f.overview.overview.mock.lastCall?.[1]]).toEqual(['r1', 'r1']);
});

it('says when trades arrived after the analysis, and analyses all of them', async () => {
  await show(overview({ results: results({ isOutdated: true }) }));
  expect(page().textContent).toContain('Trades arrived after this analysis, so these figures do not include them.');
  button('Analyse all trades').click();
  await settle();
  expect([f.trades.analyse.mock.calls, f.address.place().run]).toEqual([[['s1', 'all']], 'r3']);
});

it.each([
  ['import', 'Next step: add your trades', ['Import trades', 'New trade']],
  ['analysis', 'Next step: analyse your trades', ['Analyse all trades', 'Open the blotter']],
] as const)('without results it names the next step: %s', async (nextStep, title, ways) => {
  await show(overview({ results: null, nextStep, imports: [], runs: [], tickets: 0 }));
  const step = page().querySelector('section[aria-label="Next step"]')!;
  expect([step.querySelector('h2')!.textContent, [...step.querySelectorAll('a, button')].map((x) => x.textContent.trim())]).toEqual([title, [...ways]]);
  expect(page().textContent).toContain('Nothing has been imported yet.');
  expect(page().textContent).toContain('Nothing has been analysed yet.');
});

it('an analysis that is not possible says why, and the page stays', async () => {
  f.trades.analyse.mockRejectedValue(new Problem('NO_TRADES', 'There is no closed trade yet.'));
  await show(overview({ results: null, nextStep: 'analysis' }));
  button('Analyse all trades').click();
  await settle();
  expect([document.querySelector('mat-snack-bar-container')?.textContent.includes('There is no closed trade yet.'), button('Analyse all trades').disabled]).toEqual([true, false]);
});

it.each([
  [overview({ results: results({ isDemo: true }) }), true],
  [overview(), false],
  [overview({ results: null, nextStep: 'analysis', imports: [{ ...overview().imports[0]!, isDemo: true }] }), true],
  [overview({ results: null, nextStep: 'import', imports: [{ ...overview().imports[0]!, isDemo: true, isStored: false }] }), false],
])('demo data has its mark, with results and without', async (answer, isDemo) => {
  await show(answer);
  expect(page().textContent.includes('Demo data, not real results')).toBe(isDemo);
});

it('a question only opens the assistant, and an empty one does nothing', async () => {
  await show();
  const ask = () => page().querySelector<HTMLButtonElement>('tp-ask-panel button')!.click();
  ask();
  expect(f.address.opened).toEqual([]);
  page().querySelector<HTMLInputElement>('tp-ask-panel input')!.value = ' Why did ORB-1 lose? ';
  ask();
  expect(f.address.opened).toEqual([{ page: '/assistant', more: { question: 'Why did ORB-1 lose?' } }]);
});

it('a problem is shown with its way on', async () => {
  f.overview.overview.mockRejectedValueOnce(new Problem('DATABASE_UNAVAILABLE', 'The database does not answer.'));
  made = TestBed.createComponent(OverviewPage);
  await settle();
  expect(text('tp-problem')).toContain('The database does not answer.');
  button('Try again').click();
  await settle();
  expect(text('section[aria-label=Result]')).toContain('+$60.00');
});
