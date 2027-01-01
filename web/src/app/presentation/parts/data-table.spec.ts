import { Component } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';

import { fakes, provideFakes } from '../../../testing/examples';
import type { TableColumn } from '../../domain/table';
import { Cell, Foot } from './cell';
import { DataTable } from './data-table';
import { provideIcons } from './icons';

interface Row {
  readonly file: string;
  readonly count: number;
}
const columns: readonly TableColumn<Row>[] = [
  { name: 'file', label: 'File', value: (r) => r.file },
  { name: 'count', label: 'Count', value: (r) => r.count, isNumber: true, mark: (r) => (r.count > 1000 ? 'review' : 'ok') },
  { name: 'note', label: 'Note', value: () => 'n', isExtra: true },
];

let f: ReturnType<typeof fakes>;
let made: ComponentFixture<DataTable<Row>>;
const page = () => made.nativeElement as HTMLElement;
const button = (name: string) => [...page().querySelectorAll('button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent).trim().startsWith(name))!;
const firstCells = () => [...page().querySelectorAll('tr.mat-mdc-row td:first-child')].map((x) => x.textContent.trim());
const heads = () => [...page().querySelectorAll('th')].map((x) => x.textContent.trim());
const show = async (rows: readonly Row[], more: Record<string, unknown> = {}) => {
  f = fakes();
  TestBed.configureTestingModule({ providers: [...provideFakes(f), provideIcons()] });
  made = TestBed.createComponent<DataTable<Row>>(DataTable);
  for (const [name, value] of Object.entries({ heading: 'Imports', fileName: 'imports.csv', columns, rows, empty: 'Nothing yet.', ...more })) made.componentRef.setInput(name, value);
  await made.whenStable();
};
const many = (n: number) => Array.from({ length: n }, (_, i) => ({ file: `f${i + 1}`, count: i + 1 }));

it('sorts by a column in both directions, and then goes back to the first order', async () => {
  await show([{ file: 'b', count: 1104 }, { file: 'a', count: 3 }]);
  const head = page().querySelectorAll<HTMLElement>('th .mat-sort-header-container')[1]!;
  const orders: string[][] = [firstCells()];
  for (let i = 0; i < 3; i++) {
    head.click();
    await made.whenStable();
    orders.push(firstCells());
  }
  expect(orders).toEqual([['b', 'a'], ['a', 'b'], ['b', 'a'], ['b', 'a']]);
});

it('searches, and saves what was found', async () => {
  await show([{ file: 'b', count: 1104 }, { file: 'a', count: 3 }]);
  button('Search in Imports').click();
  await made.whenStable();
  const field = page().querySelector<HTMLInputElement>('[role=search] input')!;
  const type = async (text: string) => {
    field.value = text;
    field.dispatchEvent(new Event('input'));
    await made.whenStable();
  };
  await type('1,1');
  expect(firstCells()).toEqual(['b']);
  button('Download Imports').click();
  expect(f.download.files).toEqual([['imports.csv', 'File,Count,Note\r\nb,1104,n\r\n']]);
  await type('zzz');
  expect(page().textContent).toContain('No row has this text.');
  button('Search in Imports').click();
  await made.whenStable();
  expect(firstCells()).toEqual(['b', 'a']);
});

it('columns can be chosen, and the first one always stays', async () => {
  await show([{ file: 'b', count: 1104 }]);
  expect(heads()).toEqual(['File', 'Count']);
  button('Columns of Imports').click();
  await made.whenStable();
  const items = [...document.querySelectorAll<HTMLButtonElement>('[role=menuitemcheckbox]')];
  expect(items.map((x) => [x.textContent.trim(), x.getAttribute('aria-checked')])).toEqual([['Count', 'true'], ['Note', 'false']]);
  items[0]!.click();
  items[1]!.click();
  await made.whenStable();
  expect(heads()).toEqual(['File', 'Note']);
});

it('a long table has pages, and a search starts at the first one', async () => {
  await show(many(1000));
  expect(firstCells()).toHaveLength(10);
  button('Next page').click();
  await made.whenStable();
  expect(firstCells()[0]).toBe('f11');
  button('Search in Imports').click();
  await made.whenStable();
  const field = page().querySelector<HTMLInputElement>('[role=search] input')!;
  field.value = 'f99';
  field.dispatchEvent(new Event('input'));
  await made.whenStable();
  expect([firstCells()[0], firstCells().length]).toEqual(['f99', 10]);
});

it('a short table has no pages, and an empty one only its sentence', async () => {
  await show(many(10));
  expect(page().querySelector('mat-paginator')).toBeNull();
  TestBed.resetTestingModule();
  await show([]);
  expect([page().querySelector('table'), page().querySelectorAll('button').length, page().textContent.includes('Nothing yet.')]).toEqual([null, 0, true]);
});

it('a row has its button only when there is something to open, and a mark is a sign with a word', async () => {
  const opened: Row[] = [];
  await show([{ file: 'b', count: 1104 }, { file: 'a', count: 3 }], { action: 'Open', actionName: (r: Row) => (r.file === 'b' ? 'Open b' : null) });
  made.componentInstance.act.subscribe((r) => opened.push(r));
  const buttons = [...page().querySelectorAll<HTMLButtonElement>('td button')];
  buttons[0]!.click();
  expect([buttons.length, buttons[0]!.getAttribute('aria-label'), opened.map((r) => r.file)]).toEqual([1, 'Open b', ['b']]);
  expect(page().querySelectorAll('td tp-level')).toHaveLength(2);
});

@Component({
  imports: [Cell, DataTable, Foot],
  template: `
    <tp-data-table heading="Groups" [showHeading]="false" fileName="groups.csv" [rows]="rows" [columns]="columns">
      <b tpStart>choices</b>
      <ng-template tpCell="bar" [tpCellOf]="rows" let-row><i>{{ row.count }} wide</i></ng-template>
      <ng-template tpFoot="bar"><u>scale</u></ng-template>
    </tp-data-table>
  `,
})
class Drawn {
  readonly rows = many(2);
  readonly columns: readonly TableColumn<Row>[] = [...columns, { name: 'bar', label: 'Count as a bar', value: () => null, isChart: true, isSilent: true }];
}

it('a column can be drawn, with its scale below it. The drawing is not in the file', async () => {
  f = fakes();
  TestBed.configureTestingModule({ providers: [...provideFakes(f), provideIcons()] });
  made = TestBed.createComponent(Drawn) as never;
  await made.whenStable();
  const all = (selector: string) => [...page().querySelectorAll(selector)].map((x) => x.textContent.trim());
  expect([all('td i'), all('tfoot u'), all('h2.sr-only'), all('th .sr-only'), all('b')]).toEqual([['1 wide', '2 wide'], ['scale'], ['Groups'], ['Count as a bar'], ['choices']]);
  expect(page().querySelectorAll('th [role=button]')).toHaveLength(2);
  button('Download Groups').click();
  expect(f.download.files[0]![1]).toBe('File,Count,Note\r\nf1,1,n\r\nf2,2,n\r\n');
});
