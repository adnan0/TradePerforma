import { Component, input } from '@angular/core';
import { MatAccordion, MatExpansionPanel, MatExpansionPanelContent, MatExpansionPanelHeader, MatExpansionPanelTitle } from '@angular/material/expansion';

import type { Choice } from '../../domain/figures';
import type { Performance, PriceGroup, PriceSeries } from '../../domain/performance';
import type { TableColumn } from '../../domain/table';
import { DataTable } from '../parts/data-table';

const PRICES: readonly TableColumn<PriceGroup>[] = [
  { name: 'prices', label: 'Prices', value: (r) => r.prices },
  { name: 'symbols', label: 'Symbols', value: (r) => r.symbols },
  { name: 'period', label: 'Period', value: (r) => r.period },
  { name: 'provider', label: 'Provider', value: (r) => r.provider },
  { name: 'coverage', label: 'Coverage', value: (r) => r.coverage, isLong: true },
];
const SERIES: readonly TableColumn<PriceSeries>[] = [
  { name: 'symbol', label: 'Symbol', value: (r) => r.symbol },
  { name: 'prices', label: 'Prices', value: (r) => r.prices },
  { name: 'start', label: 'From', value: (r) => r.start },
  { name: 'end', label: 'To', value: (r) => r.end },
  { name: 'provider', label: 'Provider', value: (r) => r.provider },
  { name: 'adjustment', label: 'Adjusted for', value: (r) => r.adjustment },
  { name: 'dataset', label: 'Data set', value: (r) => r.dataset, isExtra: true },
  { name: 'notes', label: 'Notes', value: (r) => r.notes, isLong: true },
  { name: 'coverage', label: 'Coverage', value: (r) => r.coverage, isLong: true, isExtra: true },
];
const SETTINGS: readonly TableColumn<Choice>[] = [
  { name: 'name', label: 'Setting', value: (r) => r.code },
  { name: 'value', label: 'Value', value: (r) => r.name, isLong: true },
];

/** Where the prices came from, what was missing, how the figures were calculated, and with which settings. */
@Component({
  selector: 'tp-data-tab',
  imports: [DataTable, MatAccordion, MatExpansionPanel, MatExpansionPanelContent, MatExpansionPanelHeader, MatExpansionPanelTitle],
  host: { class: 'block' },
  template: `
    @let p = performance();
    <tp-data-table heading="Market data" fileName="market-data.csv" empty="No market data was used, so slippage, timing, and trends are not available." [rows]="p.prices" [columns]="prices" />
    @if (p.notices.length) {
      <section class="px-7 pt-6 max-sm:px-[18px]">
        <h2 class="mb-1.5">Notices</h2>
        <ul class="flex max-w-[920px] flex-col gap-2 text-ink-2">
          @for (notice of p.notices; track notice) {
            <li>{{ notice }}</li>
          }
        </ul>
      </section>
    }
    <section class="px-7 pt-6 pb-6 max-sm:px-[18px]">
      <h2 class="mb-1.5">{{ p.method.length ? 'Expected cost and normal range' : 'Calculation' }}</h2>
      <div class="flex max-w-[920px] flex-col gap-2.5 text-ink-2">
        @for (text of p.method; track text) {
          <p>{{ text }}</p>
        }
        @if (p.slippage?.notes; as notes) {
          <p>{{ notes.join(' ') }}</p>
        }
        <p class="text-small text-ink-3">Calculation method: version {{ p.version }}</p>
      </div>
    </section>
    <mat-accordion multi displayMode="flat">
      @if (p.series.length) {
        <mat-expansion-panel class="page-panel">
          <mat-expansion-panel-header><mat-panel-title>Prices of each symbol</mat-panel-title></mat-expansion-panel-header>
          <ng-template matExpansionPanelContent>
            <tp-data-table class="pb-4" heading="Prices of each symbol" [showHeading]="false" fileName="prices.csv" [rows]="p.series" [columns]="series" />
          </ng-template>
        </mat-expansion-panel>
      }
      <mat-expansion-panel class="page-panel">
        <mat-expansion-panel-header><mat-panel-title>Settings of this analysis</mat-panel-title></mat-expansion-panel-header>
        <ng-template matExpansionPanelContent>
          <tp-data-table class="pb-4" heading="Settings of this analysis" [showHeading]="false" fileName="settings.csv" [rows]="p.settings" [columns]="settings" [pageSize]="50" />
        </ng-template>
      </mat-expansion-panel>
    </mat-accordion>
  `,
})
export class DataTab {
  readonly performance = input.required<Performance>();
  protected readonly prices = PRICES;
  protected readonly series = SERIES;
  protected readonly settings = SETTINGS;
}
