import { Component, computed, input } from '@angular/core';

import { linear, ticks } from '../../domain/scale';
import type { Slippage } from '../../domain/trade';

/** The slippage of a trade as a dot beside the range that is normal for such orders, in bps. */
@Component({
  selector: 'tp-slippage-range',
  host: { class: 'block' },
  template: `
    <div role="img" [attr.aria-label]="words()">
      <div class="relative h-9">
        <span class="absolute inset-y-0 w-px bg-line-2" [style.left.%]="at().zero"></span>
        <span class="absolute top-[9px] h-[18px] rounded-[5px] bg-plum-line" [style.left.%]="at().low" [style.width.%]="at().high - at().low"></span>
        <span class="absolute top-[7px] -ml-px h-[22px] w-0.5 bg-ink-2" [style.left.%]="at().expected"></span>
        <span class="absolute top-[11px] -ml-[7px] size-3.5 rounded-full border-2 border-ground" [class]="dot()" [style.left.%]="at().slippage"></span>
      </div>
      <div class="num relative h-5 text-small text-ink-3">
        @for (tick of at().ticks; track tick.text) {
          <span class="absolute -translate-x-1/2 whitespace-nowrap" [style.left.%]="tick.place">{{ tick.text }}</span>
        }
      </div>
    </div>
    <div class="mt-2 flex flex-wrap gap-x-[18px] gap-y-1.5 text-small text-ink-3">
      <span class="inline-flex items-center gap-[7px]"><span class="size-2.5 rounded-full" [class]="dot()"></span>Your slippage, {{ slippage().slippage.text }}</span>
      <span class="inline-flex items-center gap-[7px]"><span class="h-3.5 w-0.5 bg-ink-2"></span>Expected cost, {{ slippage().expected.text }}</span>
      <span class="inline-flex items-center gap-[7px]"><span class="h-3 w-[22px] rounded bg-plum-line"></span>Normal range, 9 of 10 ordinary fills</span>
    </div>
  `,
})
export class SlippageRange {
  readonly slippage = input.required<Slippage>();

  protected readonly dot = computed(() => (this.slippage().verdict === 'above' ? 'bg-loss-mark' : 'bg-series'));
  protected readonly words = computed(() => {
    const s = this.slippage();
    return `Slippage ${s.slippage.text}. Expected cost ${s.expected.text}. Normal range from ${s.low.text} to ${s.high.text}.`;
  });
  protected readonly at = computed(() => {
    const s = this.slippage();
    const values = { zero: 0, low: s.low.value ?? 0, high: s.high.value ?? 0, expected: s.expected.value ?? 0, slippage: s.slippage.value ?? 0 };
    const [min, max] = [Math.min(...Object.values(values)), Math.max(...Object.values(values))];
    const space = (max - min || 1) * 0.08;
    const place = linear([min - space, max + space], [0, 100]);
    // The text of a mark at the very edge would be cut off
    const marks = ticks(min - space, max + space, 5).map((x) => ({ place: place(x), text: String(x).replace('-', '−') }));
    return {
      zero: place(values.zero), low: place(values.low), high: place(values.high), expected: place(values.expected), slippage: place(values.slippage),
      ticks: marks.filter((x) => x.place > 3 && x.place < 97),
    };
  });
}
