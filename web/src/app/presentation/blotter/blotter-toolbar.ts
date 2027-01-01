import { Component, computed, inject, input, signal } from '@angular/core';
import { MatButton, MatIconButton } from '@angular/material/button';
import { MatButtonToggle, MatButtonToggleGroup } from '@angular/material/button-toggle';
import { MatFormField, MatPrefix } from '@angular/material/form-field';
import { MatIcon } from '@angular/material/icon';
import { MatInput } from '@angular/material/input';
import { MatMenu, MatMenuItem, MatMenuTrigger } from '@angular/material/menu';
import { MatOption, MatSelect, MatSelectTrigger } from '@angular/material/select';
import { MatTooltip } from '@angular/material/tooltip';

import { BlotterStore, COLUMNS } from '../../application/blotter.store';
import type { FilterName } from '../../domain/blotter-table';

const FILTERS: readonly { readonly name: FilterName; readonly label: string }[] = [
  { name: 'broker', label: 'Broker' },
  { name: 'strategy', label: 'Strategy' },
  { name: 'execution', label: 'Execution' },
  { name: 'source', label: 'Source' },
  { name: 'findings', label: 'Findings' },
  { name: 'status', label: 'Status' },
];

/** What the table shows: symbol, group, filters, and columns. */
@Component({
  selector: 'tp-blotter-toolbar',
  imports: [
    MatButton, MatButtonToggle, MatButtonToggleGroup, MatFormField, MatIcon, MatIconButton, MatInput, MatMenu, MatMenuItem, MatMenuTrigger, MatOption, MatPrefix, MatSelect,
    MatSelectTrigger, MatTooltip,
  ],
  host: { class: 'flex flex-wrap items-center gap-2.5 border-b border-line px-7 py-3.5 max-sm:px-[18px]', role: 'search', 'aria-label': 'Filter the trades' },
  template: `
    <mat-form-field class="w-[150px]!">
      <mat-icon matPrefix svgIcon="search" />
      <input matInput type="text" placeholder="Symbol" aria-label="Symbol" autocomplete="off" spellcheck="false" maxlength="20" [value]="store.filter().symbol" (input)="search($event)" />
    </mat-form-field>
    <mat-button-toggle-group [value]="store.filter().group" (change)="store.showGroup($event.value)" aria-label="Which trades" hideSingleSelectionIndicator>
      <mat-button-toggle value="all">All <span class="num ml-1 font-normal text-ink-3">{{ store.counts().all.toLocaleString('en-US') }}</span></mat-button-toggle>
      <mat-button-toggle value="review">To review <span class="num ml-1 font-normal text-ink-3">{{ store.counts().review.toLocaleString('en-US') }}</span></mat-button-toggle>
      <mat-button-toggle value="open">Open <span class="num ml-1 font-normal text-ink-3">{{ store.counts().open.toLocaleString('en-US') }}</span></mat-button-toggle>
    </mat-button-toggle-group>
    @for (f of visible(); track f.name) {
      <mat-form-field class="w-auto!">
        <mat-select
          multiple
          class="min-w-[72px]"
          panelWidth="260px"
          [placeholder]="f.label"
          [aria-label]="f.label"
          [value]="store.filter().chosen[f.name]"
          (selectionChange)="store.choose(f.name, $event.value)"
        >
          <mat-select-trigger><span class="font-medium">{{ f.label }}</span>&ngsp;<span class="num ml-1 text-plum">{{ store.filter().chosen[f.name].length }}</span></mat-select-trigger>
          @for (value of store.options()[f.name]; track value) {
            <mat-option [value]="value">{{ value }}</mat-option>
          }
        </mat-select>
      </mat-form-field>
    }
    <button matButton="outlined" [attr.aria-expanded]="showsAll()" (click)="showsAll.set(!showsAll())">
      <mat-icon svgIcon="settings" />{{ showsAll() ? 'Fewer filters' : 'More filters' }}
    </button>
    @if (store.isFiltered()) {
      <button matButton (click)="store.clearFilters()">Clear filters</button>
    }
    <span class="flex-1"></span>
    <button matButton [matMenuTriggerFor]="columns"><mat-icon svgIcon="columns" />Columns</button>
    <mat-menu #columns="matMenu" xPosition="before">
      @for (c of allColumns; track c.name) {
        <!-- The menu stays open, so that several columns can be chosen -->
        <button mat-menu-item role="menuitemcheckbox" [attr.aria-checked]="store.columns().includes(c.name)" (click)="$event.stopPropagation(); store.toggleColumn(c.name)">
          <mat-icon svgIcon="check" [class.invisible]="!store.columns().includes(c.name)" />{{ c.name === 'pnl' ? store.pnlLabel() : c.label }}
        </button>
      }
    </mat-menu>
    <button matIconButton (click)="store.saveCsv()" matTooltip="Download these trades as a CSV file" aria-label="Download these trades as a CSV file"><mat-icon svgIcon="download" /></button>
  `,
})
export class BlotterToolbar {
  /** Less space, because a trade is open at the side */
  readonly isNarrow = input(false);
  protected readonly store = inject(BlotterStore);
  protected readonly allColumns = COLUMNS;
  protected readonly showsAll = signal(false);
  /** A filter with a choice is always in sight, so that nobody wonders where the trades are. */
  protected readonly visible = computed(() => {
    const few = this.isNarrow() ? 1 : 3;
    return FILTERS.filter((f, i) => this.showsAll() || i < few || this.store.filter().chosen[f.name].length > 0);
  });

  protected search(event: Event): void {
    this.store.search((event.target as HTMLInputElement).value);
  }
}
