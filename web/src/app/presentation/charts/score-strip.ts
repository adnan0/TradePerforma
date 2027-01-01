import { Component, computed, input } from '@angular/core';

import type { Line } from '../../domain/trade';
import { Meaning } from '../parts/trade-parts';

/** A score from 0 to 100 as a dot on its line. */
@Component({
  selector: 'tp-score',
  imports: [Meaning],
  host: { class: 'block' },
  template: `
    <div class="grid min-h-9 grid-cols-[minmax(0,1fr)_150px_74px] items-center gap-3.5 max-sm:grid-cols-[minmax(0,1fr)_90px_56px]">
      <span class="flex items-center gap-1.5">{{ score().label }} <tp-meaning [text]="score().meaning" /></span>
      <span class="relative block h-3.5" aria-hidden="true">
        <span class="absolute inset-x-0 top-[5px] h-1 rounded-sm bg-track"></span>
        @if (place() !== null) {
          <span class="absolute top-0 -ml-[7px] size-3.5 rounded-full border-2 border-ground bg-series" [style.left.%]="place()"></span>
        }
      </span>
      <span class="num text-right font-medium">{{ score().value.text }}</span>
    </div>
    @if (score().note) {
      <p class="mb-1 text-small text-ink-3">{{ score().note }}</p>
    }
  `,
})
export class ScoreStrip {
  readonly score = input.required<Line>();
  protected readonly place = computed(() => {
    const value = this.score().value.value;
    return value === null ? null : Math.min(100, Math.max(0, value));
  });
}
