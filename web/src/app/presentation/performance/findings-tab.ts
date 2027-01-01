import { Component, computed, input, output } from '@angular/core';
import { MatButtonToggle, MatButtonToggleGroup } from '@angular/material/button-toggle';

import { type FindingLine, findingKinds, findingsOfKind } from '../../domain/performance';
import type { TableColumn } from '../../domain/table';
import { Cell } from '../parts/cell';
import { DataTable } from '../parts/data-table';

const COLUMNS: readonly TableColumn<FindingLine>[] = [
  { name: 'trade', label: 'Trade', value: (r) => r.trade, text: (r) => `${r.trade} ${r.about}` },
  { name: 'opened', label: 'Opened', value: (r) => r.opened.full, text: (r) => r.opened.text },
  { name: 'name', label: 'Finding', value: (r) => r.name, mark: (r) => r.level },
  { name: 'text', label: 'What was measured', value: (r) => r.text, isLong: true },
  { name: 'level', label: 'Level', value: (r) => (r.level === 'review' ? 'Review' : 'Info'), isExtra: true },
  { name: 'strategy', label: 'Strategy', value: (r) => r.strategy, text: (r) => r.strategy ?? 'Not recorded', isExtra: true },
];

/** Everything that was found, by type. A single trade opens in the blotter. */
@Component({
  selector: 'tp-findings-tab',
  imports: [Cell, DataTable, MatButtonToggle, MatButtonToggleGroup],
  host: { class: 'block pb-7' },
  template: `
    <tp-data-table
      class="[--mat-table-row-item-container-height:52px]"
      heading="Findings"
      [showHeading]="!findings().length"
      fileName="findings.csv"
      [empty]="nothingFound()"
      [rows]="shown()"
      [columns]="columns"
      action="Analysis"
      [actionName]="actionName"
      (act)="openTrade.emit($event.key!)"
    >
      @if (findings().length) {
        <mat-button-toggle-group tpStart class="many-choices" aria-label="Type of finding" hideSingleSelectionIndicator [value]="chosen()" (change)="show.emit($event.value)">
          @for (kind of kinds(); track kind.code) {
            <mat-button-toggle [value]="kind.code">{{ kind.name }}<span class="num ml-2 font-normal text-ink-3">{{ kind.count.toLocaleString('en-US') }}</span></mat-button-toggle>
          }
        </mat-button-toggle-group>
      }
      <ng-template tpCell="trade" [tpCellOf]="findings()" let-row><span>{{ row.trade }}</span><span class="ml-[7px] font-normal text-ink-3">{{ row.about }}</span></ng-template>
    </tp-data-table>
    @if (notChecked()) {
      <p class="px-7 pt-4 text-small text-ink-3 max-sm:px-[18px]">Not checked, because no limit is set: {{ notChecked() }}.</p>
    }
  `,
})
export class FindingsTab {
  readonly findings = input.required<readonly FindingLine[]>();
  readonly nothingFound = input.required<string>();
  readonly notChecked = input.required<string>();
  readonly view = input<string | null>(null);
  readonly show = output<string>();
  readonly openTrade = output<string>();

  protected readonly columns = COLUMNS;
  protected readonly kinds = computed(() => findingKinds(this.findings()));
  /** A type that this analysis does not have means all of them. */
  protected readonly chosen = computed(() => this.kinds().find((k) => k.code === this.view())?.code ?? '');
  protected readonly shown = computed(() => findingsOfKind(this.findings(), this.chosen()));
  protected readonly actionName = (row: FindingLine) => (row.key ? `Analysis of ${row.trade}, ${row.opened.text}` : null);
}
