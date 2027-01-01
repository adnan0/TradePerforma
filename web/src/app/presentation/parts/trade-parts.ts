import { Component, computed, input } from '@angular/core';
import { MatIcon } from '@angular/material/icon';
import { MatTooltip } from '@angular/material/tooltip';

import { type Figure, tone } from '../../domain/figures';
import { type Line, type Point, textParts } from '../../domain/trade';

const LOOK = {
  review: { icon: 'flag', color: 'text-review-mark', name: 'To review' },
  info: { icon: 'info', color: 'text-plum', name: 'Information' },
  ok: { icon: 'check', color: 'text-gain-mark', name: 'In order' },
  skipped: { icon: 'x', color: 'text-ink-3', name: 'Not checked' },
} as const;

/** The mark in front of a finding. Its meaning is also there as a word, for a screen reader. */
@Component({
  selector: 'tp-level',
  imports: [MatIcon],
  host: { class: 'inline-flex', '[class]': 'look().color' },
  template: `<mat-icon [svgIcon]="look().icon" class="size-[17px]!" /><span class="sr-only">{{ look().name }}: </span>`,
})
export class Level {
  readonly level = input.required<Point['level']>();
  protected readonly look = computed(() => LOOK[this.level()]);
}

/** A gain in green with a plus, a loss in red with a minus. */
@Component({
  selector: 'tp-money',
  host: { class: 'num', '[class.text-gain]': "tone() === 'gain'", '[class.text-loss]': "tone() === 'loss'" },
  template: `{{ figure().text }}`,
})
export class Money {
  readonly figure = input.required<Figure>();
  protected readonly tone = computed(() => tone(this.figure().value));
}

/** A text in which some figures are bold. */
@Component({
  selector: 'tp-rich-text',
  // In one line, because a line break would be shown as a space before a comma
  template: `@for (part of parts(); track $index) {@if (part.strong) {<strong class="font-semibold text-ink">{{ part.text }}</strong>} @else {<span>{{ part.text }}</span>}}`,
})
export class RichText {
  readonly text = input.required<string>();
  protected readonly parts = computed(() => textParts(this.text()));
}

/** What a figure means. The text opens with the mouse and with the keyboard. */
@Component({
  selector: 'tp-meaning',
  imports: [MatIcon, MatTooltip],
  host: { class: 'inline-flex' },
  template: `
    <button type="button" class="inline-flex cursor-help rounded text-ink-3" [matTooltip]="text()" aria-label="What this means">
      <mat-icon svgIcon="info" class="size-[15px]!" />
    </button>
  `,
})
export class Meaning {
  readonly text = input.required<string>();
}

/** One figure with its name. */
@Component({
  selector: 'tp-line',
  imports: [Meaning, Money],
  host: { class: 'block py-[7px]' },
  template: `
    <div class="flex justify-between gap-4">
      <span class="flex items-center gap-1.5 text-ink-2">
        {{ line().label }}
        @if (line().meaning) {
          <tp-meaning [text]="line().meaning" />
        }
      </span>
      @if (line().signed) {
        <tp-money class="font-medium" [figure]="line().value" />
      } @else {
        <span class="num text-right font-medium">{{ line().value.text }}</span>
      }
    </div>
    @if (line().note) {
      <p class="text-small text-ink-3">{{ line().note }}</p>
    }
  `,
})
export class FigureLine {
  readonly line = input.required<Line>();
}
