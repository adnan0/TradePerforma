import { Component, input } from '@angular/core';

/** A gain to the right of zero or a loss to the left of it. Its amount stands beside it as text. */
@Component({
  selector: 'tp-zero-bar',
  host: { class: 'relative block h-10', 'aria-hidden': 'true' },
  template: `
    <span class="absolute inset-y-0 w-px bg-line-2" [style.left.%]="zero()"></span>
    <span class="absolute top-3 h-4" [class]="isLoss() ? 'rounded-l bg-loss-mark' : 'rounded-r bg-gain-mark'" [style.left.%]="bar().left" [style.width.%]="bar().width"></span>
  `,
})
export class ZeroBar {
  readonly zero = input.required<number>();
  readonly bar = input.required<{ readonly left: number; readonly width: number }>();
  readonly isLoss = input.required<boolean>();
}
