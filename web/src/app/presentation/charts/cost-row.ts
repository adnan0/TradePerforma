import { Component, computed, input } from '@angular/core';

import type { CostPlace, CostScale } from '../../domain/performance';
import type { CostRange } from '../../domain/trade';

/** Slippage as a dot, the expected cost as a line, and the normal range as a bar. */
@Component({
  selector: 'tp-cost-row',
  host: { class: 'relative block h-9', role: 'img', '[attr.aria-label]': 'words()' },
  template: `
    <span class="absolute inset-y-0 w-px bg-line-2" [style.left.%]="place().zero"></span>
    <span class="absolute top-[9px] h-[18px] rounded-[5px] bg-plum-line" [style.left.%]="place().low" [style.width.%]="place().high - place().low"></span>
    <span class="absolute top-[7px] -ml-px h-[22px] w-0.5 bg-ink-2" [style.left.%]="place().expected"></span>
    <span
      class="absolute top-[11px] -ml-[7px] size-3.5 rounded-full border-2 border-ground"
      [class]="cost().verdict === 'above' ? 'bg-loss-mark' : 'bg-series'"
      [style.left.%]="place().slippage"
    ></span>
  `,
})
export class CostRow {
  readonly cost = input.required<CostRange>();
  readonly place = input.required<CostPlace>();
  protected readonly words = computed(() => {
    const c = this.cost();
    return `Slippage ${c.slippage.text}. Expected cost ${c.expected.text}. Normal range from ${c.low.text} to ${c.high.text}.`;
  });
}

/** The scale in bps below one or more of them. */
@Component({
  selector: 'tp-cost-axis',
  host: { class: 'num relative block h-5 text-small text-ink-3', 'aria-hidden': 'true' },
  template: `
    @for (tick of scale().ticks; track tick.text) {
      <span class="absolute -translate-x-1/2 whitespace-nowrap" [style.left.%]="tick.place">{{ tick.text }}</span>
    }
  `,
})
export class CostAxis {
  readonly scale = input.required<CostScale>();
}
