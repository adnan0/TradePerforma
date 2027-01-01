import { content, fileCheck, rejected } from '../../testing/examples';
import { canImport, fileProblem, fileSummary, type ImportChoices, importedText, isDemoFile, missingFields, needsTimeZone, rowsToImport, suggestedColumns, usualFields } from './import';

const none: ImportChoices = { acceptRows: [], confirmRepeat: false, isDemo: false };

it('a file that is empty or too large is not sent', () => {
  expect(fileProblem({ name: 'a.csv', size: 25 * 1024 * 1024 }, 25)).toBeNull();
  expect(fileProblem({ name: 'a.csv', size: 25 * 1024 * 1024 + 1 }, 25)).toContain('larger than 25 MB');
  expect(fileProblem({ name: 'a.csv', size: 0 }, 25)).toBe('a.csv is empty.');
});

it('says how many columns are recognised', () => {
  expect(fileSummary(content())).toBe('7 rows, 6 columns. 5 columns recognised, 1 not.');
  expect(fileSummary(content({ rows: 1, columns: ['ticker', 'action', 'qty', 'price', 'time'] }))).toBe('1 row, 5 columns. Every column was recognised.');
});

it('a required field needs a column, and optional ones can be left out', () => {
  const { fields } = content();
  const columns = suggestedColumns(fields);
  expect([columns['symbol'], 'fees' in columns, missingFields(fields, columns).length]).toEqual(['ticker', false, 0]);
  expect(missingFields(fields, { ...columns, side: '' }).map((f) => f.label)).toEqual(['Side']);
  expect(usualFields(fields).map((f) => f.name)).not.toContain('trader');
  expect(usualFields([{ ...fields[6]!, options: ['a', 'b'] }])).toHaveLength(1);
});

it('a possible duplicate counts only when the user keeps it', () => {
  const check = fileCheck({ accepted: 0, candidates: [4, 5] });
  expect([canImport(check, none), rowsToImport(check, { ...none, acceptRows: [5] }), canImport(check, { ...none, acceptRows: [5] })]).toEqual([false, 1, true]);
});

it('a file that was imported before needs a second yes', () => {
  const check = fileCheck({ isRepeat: true });
  expect([canImport(check, none), canImport(check, { ...none, confirmRepeat: true }), canImport(null, none)]).toEqual([false, true, false]);
});

it('asks for the time zone only when the times need one and none is chosen', () => {
  const check = fileCheck({ rejectedRows: [rejected(2, 'AMBIGUOUS_TIME')] });
  expect([needsTimeZone(check, null), needsTimeZone(check, 'UTC'), needsTimeZone(fileCheck(), null), needsTimeZone(null, null)]).toEqual([true, false, false, false]);
});

it('says what was stored', () => {
  const text = (accepted: number, rejects: number, duplicates: number) => importedText({ id: 'x', accepted, rejected: rejects, duplicates });
  expect(text(2, 4, 1)).toBe('Imported 2 rows. 4 were rejected and 1 was a duplicate.');
  expect([text(1104, 0, 0), text(1, 1, 0), text(0, 0, 2)]).toEqual(['Imported 1,104 rows.', 'Imported 1 row. 1 was rejected.', 'Imported 0 rows. 2 were duplicates.']);
  expect([isDemoFile('demo_orders.fix'), isDemoFile('my_demo.csv')]).toEqual([true, false]);
});
