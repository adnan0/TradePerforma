import { Component, computed, input, output } from '@angular/core';
import { MatButtonToggle, MatButtonToggleGroup } from '@angular/material/button-toggle';
import { MatIcon } from '@angular/material/icon';

import { barPlaces } from '../../domain/overview';
import { type Breakdown, costScale, type GroupLine } from '../../domain/performance';
import type { TableColumn } from '../../domain/table';
import { CostAxis, CostRow } from '../charts/cost-row';
import { ZeroBar } from '../charts/zero-bar';
import { Cell, Foot } from '../parts/cell';
import { DataTable } from '../parts/data-table';
import { Money } from '../parts/trade-parts';

/** Where the full name is too long for a button */
const SHORT: Readonly<Record<string, string>> = { peak_hour: 'Peak hours', strategy_regime: 'Strategy and trend', execution_type: 'Manual or algorithm' };

/** The results by strategy, broker, time of day, and so on, with what limits the comparison. */
@Component({
  selector: 'tp-breakdown-tab',
  imports: [Cell, CostAxis, CostRow, DataTable, Foot, MatButtonToggle, MatButtonToggleGroup, MatIcon, Money, ZeroBar],
  host: { class: 'block pb-7' },
  template: `
    @if (shown(); as s) {
      <!-- Another breakdown has other columns, so it is another table -->
      @for (table of [s]; track table.code) {
        <tp-data-table
          class="[--mat-table-row-item-container-height:52px]"
          [heading]="pnlLabel() + ' by ' + name(table).toLowerCase()"
          [showHeading]="false"
          [fileName]="'performance-' + table.code.replace('_', '-') + '.csv'"
          empty="No closed trade has this information."
          [rows]="rows()"
          [columns]="columns()"
          [pageSize]="50"
        >
          <mat-button-toggle-group tpStart class="many-choices" aria-label="Break down by" hideSingleSelectionIndicator [value]="s.code" (change)="show.emit($event.value)">
            @for (b of breakdowns(); track b.code) {
              <mat-button-toggle [value]="b.code">{{ name(b) }}</mat-button-toggle>
            }
          </mat-button-toggle-group>
          <ng-template tpCell="average" [tpCellOf]="rows()" let-row><tp-money [figure]="row.average" /></ng-template>
          <ng-template tpCell="pnl" [tpCellOf]="rows()" let-row><tp-money [figure]="row.pnl" /></ng-template>
          <ng-template tpCell="bar" [tpCellOf]="rows()" let-row><tp-zero-bar class="min-w-[140px]" [zero]="bars().zero" [bar]="row.bar" [isLoss]="(row.pnl.value ?? 0) < 0" /></ng-template>
          <ng-template tpCell="range" [tpCellOf]="rows()" let-row>
            @if (row.cost && row.place) {
              <tp-cost-row class="min-w-[250px]" [cost]="row.cost" [place]="row.place" />
            } @else {
              <span class="text-ink-3">Not available</span>
            }
          </ng-template>
          @if (hasCosts()) {
            <ng-template tpFoot="range"><tp-cost-axis [scale]="scale()" /></ng-template>
          }
        </tp-data-table>
      }

      <div class="flex max-w-[920px] flex-col gap-3.5 px-7 pt-4 max-sm:px-[18px]">
        @if (hasCosts()) {
          <div class="flex flex-wrap gap-x-[18px] gap-y-1.5 text-small text-ink-3">
            <span class="inline-flex items-center gap-[7px]"><span class="size-2.5 rounded-full bg-series"></span>Your slippage</span>
            <span class="inline-flex items-center gap-[7px]"><span class="size-2.5 rounded-full bg-loss-mark"></span>Above normal</span>
            <span class="inline-flex items-center gap-[7px]"><span class="h-3.5 w-0.5 bg-ink-2"></span>Expected cost</span>
            <span class="inline-flex items-center gap-[7px]"><span class="h-3 w-[22px] rounded bg-plum-line"></span>Normal range, 9 of 10 ordinary fills</span>
          </div>
        }
        @for (note of s.notes; track note) {
          <p class="text-small text-ink-3">{{ note }}</p>
        }
        @if (s.chance; as chance) {
          <div class="flex gap-3 rounded-[10px] bg-wash-2 px-4 py-3.5">
            <mat-icon svgIcon="chance" class="size-[18px]! shrink-0 text-plum!" />
            <p class="min-w-0 flex-1"><strong class="font-semibold">{{ chance.title }}</strong> {{ chance.text }}</p>
          </div>
        }
      </div>
    }
  `,
})
export class BreakdownTab {
  readonly breakdowns = input.required<readonly Breakdown[]>();
  readonly pnlLabel = input.required<string>();
  readonly view = input<string | null>(null);
  readonly show = output<string>();

  protected readonly name = (b: Breakdown) => SHORT[b.code] ?? b.name;
  protected readonly shown = computed(() => this.breakdowns().find((b) => b.code === this.view()) ?? this.breakdowns()[0]);
  private readonly groups = computed(() => this.shown()?.groups ?? []);
  protected readonly bars = computed(() => barPlaces(this.groups().map((g) => g.pnl.value ?? 0)));
  protected readonly scale = computed(() => costScale(this.groups().map((g) => g.cost)));
  protected readonly hasCosts = computed(() => this.groups().some((g) => g.cost));
  protected readonly rows = computed(() => this.groups().map((g, i) => ({ ...g, bar: this.bars().bars[i]!, place: this.scale().places[i]! })));

  /** Columns without any value are left out, and then the average has its place. */
  protected readonly columns = computed<readonly TableColumn<GroupLine>[]>(() => {
    const [groups, hasCosts] = [this.groups(), this.hasCosts()];
    const known = (value: (g: GroupLine) => number | null) => groups.some((g) => value(g) !== null);
    const shown = this.shown();
    return [
      { name: 'name', label: shown ? this.name(shown) : '', value: (r) => r.name },
      { name: 'trades', label: 'Trades', value: (r) => r.trades, isNumber: true },
      { name: 'winRate', label: 'Win rate', value: (r) => r.winRate.value, text: (r) => r.winRate.text, isNumber: true },
      { name: 'average', label: 'Average per trade', value: (r) => r.average.value, text: (r) => r.average.text, isNumber: true, isExtra: hasCosts },
      { name: 'pnl', label: this.pnlLabel(), value: (r) => r.pnl.value, text: (r) => r.pnl.text, isNumber: true },
      { name: 'bar', label: `${this.pnlLabel()} as a bar`, value: () => null, isChart: true, isSilent: true },
      ...(known((g) => g.slippage.value)
        ? [{ name: 'slippage', label: 'Slippage of all trades', value: (r: GroupLine) => r.slippage.value, text: (r: GroupLine) => r.slippage.text, isNumber: true, isExtra: hasCosts }]
        : []),
      ...(hasCosts
        ? ([
            { name: 'range', label: 'Slippage and the normal range, bps', value: (r) => r.cost?.slippage.value ?? null, text: () => '', isChart: true },
            { name: 'verdict', label: 'Slippage is', value: (r) => r.cost?.label ?? null, text: (r) => r.cost?.label ?? 'Not available', mark: (r) => (r.cost ? (r.cost.verdict === 'above' ? 'review' : 'ok') : null) },
            { name: 'excess', label: 'Above expected', value: (r) => r.excess.value, text: (r) => r.excess.text, isNumber: true, isExtra: true },
          ] satisfies TableColumn<GroupLine>[])
        : []),
      ...(known((g) => g.efficiency.value)
        ? [{ name: 'efficiency', label: 'Efficiency', value: (r: GroupLine) => r.efficiency.value, text: (r: GroupLine) => r.efficiency.text, isNumber: true }]
        : []),
    ];
  });
}
