import { Component, computed, inject, signal } from '@angular/core';
import { MatButton } from '@angular/material/button';
import { MatFormField } from '@angular/material/form-field';
import { MatInput } from '@angular/material/input';
import { MatProgressBar } from '@angular/material/progress-bar';

import { FixImportStore, PASTED } from '../../application/import.store';
import type { FixLine, FixOrder } from '../../domain/import';
import type { TableColumn } from '../../domain/table';
import type { Point } from '../../domain/trade';
import { DataTable } from '../parts/data-table';
import { ProblemNotice } from '../parts/problem-notice';
import { Level } from '../parts/trade-parts';
import { type Count, Counts, Note, Option } from './check-parts';
import { FileField } from './file-field';

const STATUS: Readonly<Record<string, Point['level']>> = { Filled: 'ok', Rejected: 'review' };
const ORDERS: readonly TableColumn<FixOrder>[] = [
  { name: 'order', label: 'Order', value: (r) => r.order },
  { name: 'symbol', label: 'Symbol', value: (r) => r.symbol },
  { name: 'side', label: 'Side', value: (r) => r.side },
  { name: 'ordered', label: 'Ordered', value: (r) => r.ordered.value, text: (r) => r.ordered.text, isNumber: true },
  { name: 'filled', label: 'Filled', value: (r) => r.filled.value, text: (r) => r.filled.text, isNumber: true },
  { name: 'average', label: 'Average price', value: (r) => r.averagePrice.value, text: (r) => r.averagePrice.text, isNumber: true },
  { name: 'fills', label: 'Fills', value: (r) => r.fills, isNumber: true },
  { name: 'status', label: 'Status', value: (r) => r.status, mark: (r) => STATUS[r.status] ?? 'info' },
  { name: 'sent', label: 'Sent', value: (r) => r.sent, isExtra: true },
  { name: 'notes', label: 'Notes', value: (r) => r.notes, isExtra: true, isLong: true },
];
const LINES: readonly TableColumn<FixLine>[] = [
  { name: 'number', label: 'No.', value: (r) => r.number },
  { name: 'type', label: 'Type', value: (r) => r.type },
  { name: 'order', label: 'Order', value: (r) => r.order },
  { name: 'result', label: 'Result', value: (r) => r.result, mark: (r) => (r.result === 'Valid' ? 'ok' : 'review') },
  { name: 'reason', label: 'Notes', value: (r) => r.reason, isLong: true },
];
/** So many notes stand beside the counts. All of them are beside their messages. */
const SHORT_LIST = 4;

/** A FIX log: the orders that its messages make, and the messages that bring nothing. */
@Component({
  selector: 'tp-fix-import',
  imports: [Counts, DataTable, FileField, Level, MatButton, MatFormField, MatInput, MatProgressBar, Note, Option, ProblemNotice],
  host: { class: 'flex min-h-full flex-wrap items-stretch' },
  templateUrl: './fix-import.html',
})
export class FixImport {
  protected readonly store = inject(FixImportStore);
  protected readonly orders = ORDERS;
  protected readonly lines = LINES;
  protected readonly isPasting = signal(false);

  protected readonly name = computed(() => (this.store.file()?.name === PASTED ? 'Pasted messages' : (this.store.file()?.name ?? null)));
  protected readonly counts = computed<readonly Count[]>(() => {
    const check = this.store.check();
    if (!check) return [];
    return [
      { value: check.valid, label: 'Valid messages', level: 'ok' },
      { value: check.rejected, label: 'Rejected', level: 'review' },
      { value: check.repeats, label: 'Repeated', level: 'info' },
      { value: check.orders.length, label: 'Orders', level: 'info' },
    ];
  });
  /** In a log that was imported before, every fill has the note that it is counted already. One sentence says that better. */
  protected readonly notes = computed(() => (this.store.check()?.isRepeat ? [] : (this.store.check()?.warnings ?? [])));
  protected readonly shortNotes = computed(() => this.notes().slice(0, SHORT_LIST));

  protected choose(file: File): void {
    this.isPasting.set(false);
    this.store.choose(file);
  }

  protected paste(text: string): void {
    this.store.paste(text);
    if (this.store.file()) this.isPasting.set(false);
  }

  protected pasteOther(): void {
    this.store.clear();
    this.isPasting.set(true);
  }
}
