import { Component, computed, input, output } from '@angular/core';

import type { AnalysedTrade } from '../../domain/performance';
import type { TableColumn } from '../../domain/table';
import { Cell } from '../parts/cell';
import { DataTable } from '../parts/data-table';
import { Money } from '../parts/trade-parts';

/** Every trade of the analysis with its result and its execution. */
@Component({
  selector: 'tp-trades-tab',
  imports: [Cell, DataTable, Money],
  host: { class: 'block pb-3' },
  template: `
    <tp-data-table heading="Trades" fileName="analysed-trades.csv" empty="No trade is in this analysis." [rows]="trades()" [columns]="columns()" [pageSize]="50" action="Analysis" [actionName]="actionName" (act)="openTrade.emit($event.key!)">
      <ng-template tpCell="trade" [tpCellOf]="trades()" let-row><span>{{ row.symbol }}</span><span class="ml-[7px] font-normal text-ink-3">{{ row.side }} {{ row.quantity.text }}</span></ng-template>
      <ng-template tpCell="pnl" [tpCellOf]="trades()" let-row>
        @if (row.pnl) {
          <tp-money [figure]="row.pnl" />
        } @else {
          <span class="inline-flex h-6 items-center rounded-[7px] bg-wash-2 px-2 text-small font-medium text-ink-2">{{ row.status }}</span>
        }
      </ng-template>
    </tp-data-table>
  `,
})
export class TradesTab {
  readonly trades = input.required<readonly AnalysedTrade[]>();
  readonly pnlLabel = input.required<string>();
  readonly openTrade = output<string>();

  protected readonly actionName = (row: AnalysedTrade) => (row.key ? `Analysis of ${row.symbol}, ${row.opened.text}` : null);
  protected readonly columns = computed<readonly TableColumn<AnalysedTrade>[]>(() => {
    const hasCosts = this.trades().some((t) => t.verdict);
    return [
      { name: 'trade', label: 'Trade', value: (r) => r.symbol, text: (r) => `${r.symbol} ${r.side} ${r.quantity.text}` },
      { name: 'side', label: 'Side', value: (r) => r.side, isExtra: true },
      { name: 'quantity', label: 'Quantity', value: (r) => r.quantity.value, text: (r) => r.quantity.text, isNumber: true, isExtra: true },
      { name: 'opened', label: 'Opened', value: (r) => r.opened.full, text: (r) => r.opened.text },
      { name: 'closed', label: 'Closed', value: (r) => r.closed?.full ?? null, text: (r) => r.closed?.text ?? 'Not closed', isExtra: true },
      { name: 'entry', label: 'Entry price', value: (r) => r.entry.value, text: (r) => r.entry.text, isNumber: true, isExtra: true },
      { name: 'exit', label: 'Exit price', value: (r) => r.exit?.value ?? null, text: (r) => r.exit?.text ?? 'Not closed', isNumber: true, isExtra: true },
      { name: 'pnl', label: this.pnlLabel(), value: (r) => r.pnl?.value ?? null, text: (r) => r.pnl?.text ?? r.status, isNumber: true },
      { name: 'slippage', label: 'Slippage', value: (r) => r.slippage.value, text: (r) => r.slippage.text, isNumber: true },
      { name: 'expected', label: 'Expected', value: (r) => r.expected.value, text: (r) => r.expected.text, isNumber: true, isExtra: !hasCosts },
      { name: 'verdict', label: 'Slippage is', value: (r) => (r.verdict ? r.verdictText : null), text: (r) => r.verdictText, mark: (r) => (r.verdict ? (r.verdict === 'above' ? 'review' : 'ok') : null), isExtra: !hasCosts },
      { name: 'efficiency', label: 'Efficiency', value: (r) => r.efficiency.value, text: (r) => r.efficiency.text, isNumber: true },
      { name: 'trend', label: 'Market trend', value: (r) => r.trend },
      { name: 'strategy', label: 'Strategy', value: (r) => r.strategy, text: (r) => r.strategy ?? 'Not recorded' },
      { name: 'broker', label: 'Broker', value: (r) => r.broker, text: (r) => r.broker ?? 'Not recorded', isExtra: true },
      { name: 'status', label: 'Status', value: (r) => r.status, isExtra: true },
    ];
  });
}
