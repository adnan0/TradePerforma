import { cellText, searchRows, sortBy, tableCsv, type TableColumn } from './table';

interface Row {
  readonly file: string;
  readonly count: number | null;
}
const columns: readonly TableColumn<Row>[] = [
  { name: 'file', label: 'File', value: (r) => r.file },
  { name: 'count', label: 'Count', value: (r) => r.count, isNumber: true },
  { name: 'state', label: 'State', value: (r) => r.count, text: (r) => (r.count ? 'Full' : 'Empty'), isExtra: true },
];
const rows: readonly Row[] = [{ file: 'b.csv', count: 1104 }, { file: '=cmd.csv', count: null }, { file: 'a.fix', count: 7 }];

it('shows numbers with their separators, and the finished text where there is one', () => {
  expect(rows.map((r) => cellText(columns[1]!, r))).toEqual(['1,104', '', '7']);
  expect(cellText(columns[2]!, rows[0]!)).toBe('Full');
});

it('finds rows by every word, in what is shown', () => {
  expect(searchRows(rows, columns, ' CSV  1,1 ')).toEqual([rows[0]]);
  expect([searchRows(rows, columns, 'empty').length, searchRows(rows, columns, '').length, searchRows(rows, columns, 'zzz').length]).toEqual([1, 3, 0]);
});

it('sorts in both directions and keeps rows without a value at the end', () => {
  expect(sortBy(rows, columns[1]!.value, false).map((r) => r.count)).toEqual([7, 1104, null]);
  expect(sortBy(rows, columns[1]!.value, true).map((r) => r.count)).toEqual([1104, 7, null]);
  expect(sortBy(rows, columns[0]!.value, false).at(-1)!.file).toBe('b.csv');
});

it('the file has all columns with plain numbers, and no text that a spreadsheet would run', () => {
  expect(tableCsv(rows, columns)).toBe("File,Count,State\r\nb.csv,1104,1104\r\n'=cmd.csv,,\r\na.fix,7,7\r\n");
});
