import { Component, computed, input } from '@angular/core';

import { costScale } from '../../domain/performance';
import type { CostRange } from '../../domain/trade';
import { CostAxis, CostRow } from './cost-row';

/** Slippage as a dot beside the range that is normal for such orders, in bps, with its scale and its legend. */
@Component({
  selector: 'tp-slippage-range',
  imports: [CostAxis, CostRow],
  host: { class: 'block' },
  template: `
    <tp-cost-row [cost]="slippage()" [place]="scale().places[0]!" />
    <tp-cost-axis [scale]="scale()" />
    @if (hasLegend()) {
      <div class="mt-2 flex flex-wrap gap-x-[18px] gap-y-1.5 text-small text-ink-3">
        <span class="inline-flex items-center gap-[7px]"><span class="size-2.5 rounded-full" [class]="dot()"></span>Your slippage, {{ slippage().slippage.text }}</span>
        <span class="inline-flex items-center gap-[7px]"><span class="h-3.5 w-0.5 bg-ink-2"></span>Expected cost, {{ slippage().expected.text }}</span>
        <span class="inline-flex items-center gap-[7px]"><span class="h-3 w-[22px] rounded bg-plum-line"></span>Normal range, 9 of 10 ordinary fills</span>
      </div>
    }
  `,
})
export class SlippageRange {
  readonly slippage = input.required<CostRange>();
  /** False where a text beside it names the figures */
  readonly hasLegend = input(true);

  protected readonly dot = computed(() => (this.slippage().verdict === 'above' ? 'bg-loss-mark' : 'bg-series'));
  protected readonly scale = computed(() => costScale([this.slippage()]));
}
