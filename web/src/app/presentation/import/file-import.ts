import { Component, computed, inject, signal } from '@angular/core';
import { MatButton } from '@angular/material/button';
import { MatButtonToggle, MatButtonToggleGroup } from '@angular/material/button-toggle';
import { MatFormField } from '@angular/material/form-field';
import { MatIcon } from '@angular/material/icon';
import { MatInput } from '@angular/material/input';
import { MatProgressBar } from '@angular/material/progress-bar';
import { MatOption, MatSelect } from '@angular/material/select';
import { MatCell, MatCellDef, MatColumnDef, MatHeaderCell, MatHeaderCellDef, MatHeaderRow, MatHeaderRowDef, MatRow, MatRowDef, MatTable } from '@angular/material/table';

import { FileImportStore, REJECTED_COLUMNS, REJECTED_FILE } from '../../application/import.store';
import { counted } from '../../domain/figures';
import { type AcceptedRow, type FileField as Field, fileSummary, rowsToImport, TIME_ZONES, usualFields } from '../../domain/import';
import type { TableColumn } from '../../domain/table';
import { DataTable } from '../parts/data-table';
import { ProblemNotice } from '../parts/problem-notice';
import { type Count, Counts, Note, Option } from './check-parts';
import { FileField } from './file-field';

const FIRST_ROWS: readonly TableColumn<AcceptedRow>[] = [
  { name: 'time', label: 'Time', value: (r) => r.time },
  { name: 'symbol', label: 'Symbol', value: (r) => r.symbol },
  { name: 'side', label: 'Side', value: (r) => r.side },
  { name: 'quantity', label: 'Quantity', value: (r) => r.quantity.value, text: (r) => r.quantity.text, isNumber: true },
  { name: 'price', label: 'Price', value: (r) => r.price.value, text: (r) => r.price.text, isNumber: true },
  { name: 'fees', label: 'Fees', value: (r) => r.fees.value, text: (r) => r.fees.text, isNumber: true },
  { name: 'session', label: 'Time of day', value: (r) => r.session, isExtra: true },
  { name: 'broker', label: 'Broker', value: (r) => r.broker },
  { name: 'strategy', label: 'Strategy', value: (r) => r.strategy },
];
/** So many rejected rows stand beside the counts. All of them are in the table. */
const SHORT_LIST = 5;

/** A CSV or JSON file: how its rows are read, and what came out. Every choice is checked at once. */
@Component({
  selector: 'tp-file-import',
  imports: [
    Counts, DataTable, FileField, MatButton, MatButtonToggle, MatButtonToggleGroup, MatCell, MatCellDef, MatColumnDef, MatFormField, MatHeaderCell, MatHeaderCellDef, MatHeaderRow,
    MatHeaderRowDef, MatIcon, MatInput, MatOption, MatProgressBar, MatRow, MatRowDef, MatSelect, MatTable, Note, Option, ProblemNotice,
  ],
  host: { class: 'flex min-h-full flex-wrap items-stretch' },
  templateUrl: './file-import.html',
})
export class FileImport {
  protected readonly store = inject(FileImportStore);
  protected readonly zones = TIME_ZONES;
  protected readonly firstRows = FIRST_ROWS;
  protected readonly rejectedRows = REJECTED_COLUMNS;
  protected readonly rejectedFile = REJECTED_FILE;
  protected readonly showsAll = signal(false);
  protected readonly order = ['needs', 'column', 'first'];

  protected readonly summary = computed(() => (this.store.content() ? fileSummary(this.store.content()!) : 'Reading the file…'));
  protected readonly fields = computed(() => {
    const all = this.store.content()?.fields ?? [];
    return this.showsAll() ? all : usualFields(all);
  });
  protected readonly missing = computed(() => this.store.missing().map((f) => f.label).join(', '));
  protected readonly counts = computed<readonly Count[]>(() => {
    const check = this.store.check();
    if (!check) return [];
    return [
      { value: check.accepted, label: 'Ready to import', level: 'ok' },
      { value: check.rejected, label: 'Rejected', level: 'review' },
      { value: check.duplicates, label: 'Already imported', level: 'info' },
      { value: check.candidates.length, label: 'Possible duplicates', level: 'info' },
    ];
  });
  protected readonly shortList = computed(() => this.store.check()?.rejectedRows.slice(0, SHORT_LIST) ?? []);
  protected readonly hasMore = computed(() => (this.store.check()?.rejectedRows.length ?? 0) > SHORT_LIST);
  protected readonly button = computed(() => {
    const n = rowsToImport(this.store.check(), this.store.choices());
    return n ? `Import ${counted(n, this.store.profile() === 'EXECUTION' ? 'fill' : 'trade')}` : 'Import';
  });
  protected readonly allKept = computed(() => this.store.kept().length === (this.store.check()?.candidates.length ?? 0));

  protected readonly byName = (_: number, field: Field) => field.name;

  protected firstValue(field: Field): string {
    const column = this.store.columns()[field.name];
    return (column && this.store.content()?.firstRows[0]?.[column]) || '';
  }

  protected keepAll(): void {
    this.store.kept.set(this.allKept() ? [] : (this.store.check()?.candidates ?? []));
  }
}
