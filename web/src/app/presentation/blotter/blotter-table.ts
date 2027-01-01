import { Component, computed, ElementRef, inject, input } from '@angular/core';
import { MatButton } from '@angular/material/button';
import { MatCheckbox } from '@angular/material/checkbox';
import { MatPaginator, MatPaginatorIntl, type PageEvent } from '@angular/material/paginator';
import { MatSort, MatSortHeader, type Sort } from '@angular/material/sort';
import {
  MatCell, MatCellDef, MatColumnDef, MatHeaderCell, MatHeaderCellDef, MatHeaderRow, MatHeaderRowDef, MatRow, MatRowDef, MatTable,
} from '@angular/material/table';

import { BlotterStore, PAGE_SIZES } from '../../application/blotter.store';
import { type ColumnName, findingTexts } from '../../domain/blotter-table';
import type { TradeRow } from '../../domain/trade';
import { Level, Money } from '../parts/trade-parts';

const count = (n: number) => n.toLocaleString('en-US');
function pagerTexts(): MatPaginatorIntl {
  const texts = new MatPaginatorIntl();
  texts.itemsPerPageLabel = 'Trades per page';
  texts.getRangeLabel = (page, size, all) => `${count(page * size + 1)} to ${count(Math.min((page + 1) * size, all))} of ${count(all)}`;
  return texts;
}

const NARROW: readonly ColumnName[] = ['opened', 'pnl', 'findings'];

@Component({
  selector: 'tp-blotter-table',
  imports: [
    Level, MatButton, MatCell, MatCellDef, MatCheckbox, MatColumnDef, MatHeaderCell, MatHeaderCellDef, MatHeaderRow, MatHeaderRowDef, MatPaginator, MatRow, MatRowDef, MatSort,
    MatSortHeader, MatTable, Money,
  ],
  providers: [{ provide: MatPaginatorIntl, useFactory: pagerTexts }],
  templateUrl: './blotter-table.html',
  host: { class: 'flex flex-col' },
})
export class BlotterTable {
  /** Less space, because a trade is open at the side */
  readonly isNarrow = input(false);
  protected readonly store = inject(BlotterStore);
  private readonly place = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  protected readonly pageSizes = PAGE_SIZES;
  protected readonly texts = findingTexts;
  protected readonly columns = computed(() => {
    const shown = this.store.columns();
    return this.isNarrow() ? ['symbol', ...NARROW.filter((c) => shown.includes(c)), 'analysis'] : ['tick', 'symbol', ...shown, 'analysis'];
  });
  protected readonly key = (_: number, row: TradeRow) => row.key;

  protected sort(sort: Sort): void {
    this.store.sort.set(sort.direction ? { column: sort.active as ColumnName, descending: sort.direction === 'desc' } : null);
  }

  protected turn(event: PageEvent): void {
    if (event.pageSize !== this.store.pageSize()) this.store.pageSize.set(event.pageSize);
    else this.store.page.set(event.pageIndex);
    this.place.scrollIntoView({ block: 'start' });
  }
}
