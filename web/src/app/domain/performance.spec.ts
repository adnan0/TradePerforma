import { analysisChoices, finding, performance } from '../../testing/examples';
import { allSources, choiceText, costScale, findingKinds, findingsOfKind, selectionOf, tabsOf } from './performance';

const all = { sources: ['f1', 'f2', 'tickets'], symbols: [], strategies: [], brokers: [], start: '2026-08-03', end: '2026-12-28', startingEquity: null, lossLimit: null };

it('an analysis of everything has no limits', () => {
  expect(selectionOf(all, analysisChoices())).toEqual({ files: null, tickets: true, symbols: [], strategies: [], brokers: [], start: null, end: null, startingEquity: null, lossLimit: null });
  expect([allSources(analysisChoices()), allSources(analysisChoices({ tickets: 0 }))]).toEqual([['f1', 'f2', 'tickets'], ['f1', 'f2']]);
});

it('only what was limited is sent', () => {
  const chosen = selectionOf({ ...all, sources: ['f2'], symbols: ['AMD'], start: '2026-09-01', lossLimit: '250' }, analysisChoices());
  expect([chosen.files, chosen.tickets, chosen.symbols, chosen.start, chosen.end, chosen.lossLimit]).toEqual([['f2'], false, ['AMD'], '2026-09-01', null, '250']);
  expect(selectionOf({ ...all, sources: [] }, analysisChoices())).toMatchObject({ files: [], tickets: false });
});

it('a field for several choices says what is chosen', () => {
  const symbols = ['AAPL', 'AMD', 'MSFT'];
  expect([[], ['AMD'], ['AMD', 'MSFT'], symbols].map((x) => choiceText(x, symbols, 'symbols'))).toEqual(['All 3 symbols', 'AMD', 'AMD, MSFT', '3 symbols']);
  expect(choiceText([], ['Broker A'], 'brokers')).toBe('Broker A');
});

describe('findings by type', () => {
  const of = (...counts: number[]) => counts.flatMap((n, i) => Array.from({ length: n }, () => finding({ name: `Type ${i}` })));

  it('the four most frequent ones have a button, and the rest one together', () => {
    const findings = of(1, 5, 2, 9, 4, 3);
    expect(findingKinds(findings).map((k) => [k.name, k.count])).toEqual([['All', 24], ['Type 3', 9], ['Type 1', 5], ['Type 4', 4], ['Type 5', 3], ['Other', 3]]);
    expect(findingsOfKind(findings, 'other').map((f) => f.name)).toEqual(['Type 0', 'Type 2', 'Type 2']);
    expect([findingsOfKind(findings, '').length, findingsOfKind(findings, 'Type 1').length]).toEqual([24, 5]);
  });

  it('a single type is not called other', () => {
    expect(findingKinds(of(1, 1, 1, 1, 1)).map((k) => k.code)).toEqual(['', 'Type 0', 'Type 1', 'Type 2', 'Type 3', 'Type 4']);
    expect(findingKinds([])).toEqual([{ code: '', name: 'All', count: 0 }]);
  });
});

it('all ranges have the same scale, and a group without one has no place', () => {
  const [first, second] = performance().breakdowns[0]!.groups.map((g) => g.cost);
  const scale = costScale([first!, null, second!]);
  const [a, none, b] = scale.places;
  expect(none).toBeNull();
  expect([a!.low, a!.expected, a!.high, a!.zero]).toEqual([b!.low, b!.expected, b!.high, b!.zero]);
  expect(a!.low < a!.zero && a!.zero < a!.slippage && a!.high < b!.slippage && b!.slippage < 100).toBe(true);
  expect(scale.ticks.map((t) => t.text)).toContain('0');
  expect(costScale([null]).places).toEqual([null]);
});

it('without a closed trade there are no results to draw or to compare', () => {
  expect([tabsOf(performance()).length, tabsOf(performance({ curve: null }))]).toEqual([5, ['findings', 'trades', 'data']]);
});
