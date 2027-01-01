import { NgTemplateOutlet } from '@angular/common';
import { Component, computed, contentChildren, inject, input, linkedSignal, output, signal } from '@angular/core';
import { MatButton, MatIconButton } from '@angular/material/button';
import { MatFormField, MatPrefix } from '@angular/material/form-field';
import { MatIcon } from '@angular/material/icon';
import { MatInput } from '@angular/material/input';
import { MatMenu, MatMenuItem, MatMenuTrigger } from '@angular/material/menu';
import { MatPaginator, type PageEvent } from '@angular/material/paginator';
import { MatSort, MatSortHeader, type Sort } from '@angular/material/sort';
import {
  MatCell, MatCellDef, MatColumnDef, MatFooterCell, MatFooterCellDef, MatFooterRow, MatFooterRowDef, MatHeaderCell, MatHeaderCellDef, MatHeaderRow, MatHeaderRowDef, MatRow, MatRowDef, MatTable,
} from '@angular/material/table';
import { MatTooltip } from '@angular/material/tooltip';

import { Download } from '../../application/ports/browser';
import { cellText, searchRows, sortBy, tableCsv, type TableColumn } from '../../domain/table';
import { Cell, Foot } from './cell';
import { Level } from './trade-parts';

const ACTION = 'action';

/** A table with its heading: every one can be sorted, searched, and saved, and its columns can be chosen. A long one has pages, so that it stays fast. */
@Component({
  selector: 'tp-data-table',
  imports: [
    Level, MatButton, MatCell, MatCellDef, MatColumnDef, MatFooterCell, MatFooterCellDef, MatFooterRow, MatFooterRowDef, MatFormField, MatHeaderCell, MatHeaderCellDef, MatHeaderRow,
    MatHeaderRowDef, MatIcon, MatIconButton, MatInput, MatMenu, MatMenuItem, MatMenuTrigger, MatPaginator, MatPrefix, MatRow, MatRowDef, MatSort, MatSortHeader, MatTable, MatTooltip,
    NgTemplateOutlet,
  ],
  host: { class: 'block min-w-0' },
  templateUrl: './data-table.html',
})
export class DataTable<T> {
  readonly heading = input.required<string>();
  /** False: something else stands in its place, and the heading is only for a screen reader */
  readonly showHeading = input(true);
  readonly rows = input.required<readonly T[]>();
  readonly columns = input.required<readonly TableColumn<T>[]>();
  /** Of the download */
  readonly fileName = input.required<string>();
  readonly note = input('');
  /** Shown when there is no row at all */
  readonly empty = input('');
  readonly pageSize = input(10);
  /** A button at the end of each row, for example `Open`. Its name for a screen reader comes from `actionName`; without a name there is no button. */
  readonly action = input<string | null>(null);
  readonly actionName = input<(row: T) => string | null>(() => null);
  readonly act = output<T>();

  private readonly cells = contentChildren<Cell<T>>(Cell);
  private readonly feet = contentChildren(Foot);
  protected readonly drawn = computed(() => new Map(this.cells().map((c) => [c.column(), c.template])));
  protected readonly foot = computed(() => new Map(this.feet().map((f) => [f.column(), f.template])));

  private readonly download = inject(Download);
  protected readonly sizes = [10, 50, 250];
  protected readonly isSearching = signal(false);
  protected readonly search = signal('');
  private readonly sort = signal<Sort | null>(null);
  protected readonly size = linkedSignal(() => this.pageSize());
  protected readonly chosen = linkedSignal<readonly string[]>(() => this.columns().filter((c) => !c.isExtra).map((c) => c.name));
  protected readonly found = computed(() => {
    const rows = searchRows(this.rows(), this.columns(), this.search());
    const [sort, column] = [this.sort(), this.columns().find((c) => c.name === this.sort()?.active)];
    return sort && column ? sortBy(rows, column.value, sort.direction === 'desc') : rows;
  });
  protected readonly page = linkedSignal<unknown, number>({ source: () => [this.found(), this.size()], computation: () => 0 });
  protected readonly shown = computed(() => this.found().slice(this.page() * this.size(), (this.page() + 1) * this.size()));
  protected readonly visible = computed(() => this.columns().filter((c) => this.chosen().includes(c.name)));
  protected readonly order = computed(() => [...this.visible().map((c) => c.name), ...(this.action() ? [ACTION] : [])]);
  protected readonly text = cellText;

  protected sortRows(sort: Sort): void {
    this.sort.set(sort.direction ? sort : null);
  }

  protected toggleSearch(): void {
    this.isSearching.update((x) => !x);
    if (!this.isSearching()) this.search.set('');
  }

  /** The first column says what a row is about, so it always stays. */
  protected toggleColumn(name: string): void {
    this.chosen.update((now) => (now.includes(name) ? now.filter((x) => x !== name) : [...now, name]));
  }

  protected turn(event: PageEvent): void {
    this.size.set(event.pageSize);
    this.page.set(event.pageIndex);
  }

  /** The rows that the search found, in their order, with all columns. */
  protected save(): void {
    this.download.save(this.fileName(), tableCsv(this.found(), this.columns()));
  }
}
