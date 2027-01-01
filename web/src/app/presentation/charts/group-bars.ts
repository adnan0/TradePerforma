import { Component, computed, input } from '@angular/core';

import { barPlaces, type GroupBar } from '../../domain/overview';
import { Money } from '../parts/trade-parts';
import { ZeroBar } from './zero-bar';

/** The results of several groups from one line of zero: gains to the right, losses to the left. */
@Component({
  selector: 'tp-group-bars',
  imports: [Money, ZeroBar],
  host: { class: 'block' },
  template: `
    <ul class="grid grid-cols-[fit-content(150px)_minmax(40px,1fr)_auto_auto] gap-x-3 max-sm:grid-cols-[fit-content(110px)_minmax(40px,1fr)_auto]">
      @for (row of rows(); track row.name) {
        <li class="col-span-full grid min-h-10 grid-cols-subgrid items-center">
          <span class="truncate font-semibold" [title]="row.name">{{ row.name }}</span>
          <tp-zero-bar [zero]="places().zero" [bar]="row.bar" [isLoss]="row.isLoss" />
          <tp-money class="text-right font-semibold" [figure]="row.pnl" />
          <span class="text-right text-small text-ink-3 max-sm:hidden">{{ row.trades }}</span>
        </li>
      }
    </ul>
  `,
})
export class GroupBars {
  readonly groups = input.required<readonly GroupBar[]>();
  protected readonly places = computed(() => barPlaces(this.groups().map((g) => g.pnl.value ?? 0)));
  protected readonly rows = computed(() => this.groups().map((g, i) => ({ ...g, bar: this.places().bars[i]!, isLoss: (g.pnl.value ?? 0) < 0 })));
}
