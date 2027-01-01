import { figure, ROWS, row } from '../../testing/examples';
import { canAnalyse, countGroups, filterOptions, filterRows, findingTexts, isFiltered, NO_FILTER, sortRows } from './blotter-table';
import { blotterCsv, toCsv } from './csv';

const keys = (rows: readonly { key: string }[]) => rows.map((r) => r.key).join('');
const chosen = (more: Partial<(typeof NO_FILTER)['chosen']>) => ({ ...NO_FILTER, chosen: { ...NO_FILTER.chosen, ...more } });

describe('the filters', () => {
  it('find symbols and groups', () => {
    expect(keys(filterRows(ROWS, NO_FILTER))).toBe('abcd');
    expect(keys(filterRows(ROWS, { ...NO_FILTER, symbol: ' a' }))).toBe('acd');
    expect(keys(filterRows(ROWS, { ...NO_FILTER, group: 'review' }))).toBe('b');
    expect(keys(filterRows(ROWS, { ...NO_FILTER, group: 'open' }))).toBe('c');
  });

  it('let a trade through that has one of the values in every filter', () => {
    expect(keys(filterRows(ROWS, chosen({ broker: ['Broker A', 'Broker B'] })))).toBe('abc');
    expect(keys(filterRows(ROWS, chosen({ broker: ['Broker A'], execution: ['Algorithm'] })))).toBe('c');
    expect(keys(filterRows(ROWS, chosen({ broker: ['Not recorded'] })))).toBe('d');
    expect(keys(filterRows(ROWS, chosen({ findings: ['Early exit'], status: ['Open'] })))).toBe('');
    expect(keys(filterRows(ROWS, chosen({ findings: ['None'] })))).toBe('ac');
  });

  it('offer every value of the session and count the groups', () => {
    const options = filterOptions(ROWS);
    expect([options.broker, options.source, options.findings]).toEqual([['Broker A', 'Broker B', 'Not recorded'], ['Entered', 'File'], ['Early exit', 'High slippage', 'None', 'Not checked']]);
    expect(countGroups(ROWS)).toEqual({ all: 4, review: 1, open: 1 });
    expect([isFiltered(NO_FILTER), isFiltered(chosen({ status: ['Open'] }))]).toEqual([false, true]);
  });

  it('stay fast with many trades', () => {
    const many = Array.from({ length: 10_000 }, (_, i) => row({ key: String(i), symbol: `S${i % 500}`, pnl: figure(i % 77) }));
    const started = performance.now();
    sortRows(filterRows(many, { ...chosen({ broker: ['Broker A'] }), symbol: 's' }), { column: 'pnl', descending: true });
    expect(performance.now() - started).toBeLessThan(500);
  });
});

describe('the order', () => {
  it('goes both ways and keeps rows without a value last', () => {
    expect(keys(sortRows(ROWS, { column: 'pnl', descending: false }))).toBe('bacd');
    expect(keys(sortRows(ROWS, { column: 'pnl', descending: true }))).toBe('abcd');
    expect(keys(sortRows(ROWS, { column: 'symbol', descending: false }))).toBe('adbc');
    expect(keys(sortRows(ROWS, null))).toBe('abcd');
  });
});

it('a trade without findings says why', () => {
  expect([row(), row({ check: 'prices-missing' }), row({ check: 'not-checked' })].map((r) => findingTexts(r)[0])).toEqual(['None', 'Prices missing', 'Not checked']);
});
it('an analysis needs a closed trade', () => expect([canAnalyse([ROWS[2]!]), canAnalyse([ROWS[2]!, ROWS[0]!])]).toEqual([false, true]));

describe('the file with the trades', () => {
  it('has plain numbers, and a spreadsheet cannot run any of its text', () => {
    const lines = blotterCsv([row({ broker: '=HYPERLINK("x")', strategy: 'a, b', pnl: figure(-40, '−$40.00') })], 'Net P&L').split('\r\n');
    expect(lines[0]).toContain('Net P&L,Findings');
    expect(lines[1]).toContain(',238.1,238.3,-40,None,');
    expect(lines[1]).toContain(`"'=HYPERLINK(""x"")","a, b"`);
  });
  it('writes nothing for a missing value', () => expect(toCsv(['a', 'b'], [[null, 1]])).toBe('a,b\r\n,1\r\n'));
});
