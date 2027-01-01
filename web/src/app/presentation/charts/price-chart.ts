import { Component, computed, input, signal } from '@angular/core';

import { linear, ticks, timeTicks } from '../../domain/scale';
import type { FillMark, PriceDay } from '../../domain/trade';
import { measuredWidth } from './measured-width';

const HEIGHT = 212;
const TOP = 30; // For the name of the entry
const BOTTOM = 164; // Below it stand the name of the exit and the times
const RIGHT = 54; // For the prices

/** The price of one day around the fills: a line for the last price of every minute, and a band from the lowest to the highest one. */
@Component({
  selector: 'tp-price-chart',
  host: { class: 'block' },
  template: `
    <div class="num mb-1 flex justify-between gap-4 text-small text-ink-3">
      <span>{{ day().day }}, New York time</span>
      <span aria-hidden="true">{{ under() ? under()!.time + ' · ' + price(under()!.close) : '' }}</span>
    </div>
    <svg
      class="num block w-full touch-pan-y"
      [attr.viewBox]="'0 0 ' + width() + ' ' + height"
      [attr.height]="height"
      role="img"
      [attr.aria-label]="words()"
      (pointermove)="point($event)"
      (pointerleave)="pointer.set(null)"
    >
      @for (line of drawing().prices; track line.text) {
        <line x1="0" [attr.x2]="right()" [attr.y1]="line.y" [attr.y2]="line.y" stroke="var(--line)" />
        <text [attr.x]="width()" [attr.y]="line.y + 4.5" text-anchor="end" font-size="13" fill="var(--ink-3)">{{ line.text }}</text>
      }
      @for (time of drawing().times; track time.text) {
        <text [attr.x]="time.x" [attr.y]="height - 4" text-anchor="middle" font-size="13" fill="var(--ink-3)">{{ time.text }}</text>
      }
      <path [attr.d]="drawing().band" fill="var(--series)" opacity="0.18" />
      <path [attr.d]="drawing().line" fill="none" stroke="var(--series)" stroke-width="2" stroke-linejoin="round" />
      @if (under(); as p) {
        <line [attr.x1]="x()(p.minute)" [attr.x2]="x()(p.minute)" [attr.y1]="top" [attr.y2]="bottom" stroke="var(--line-2)" />
        <circle [attr.cx]="x()(p.minute)" [attr.cy]="y()(p.close)" r="4" fill="var(--series)" stroke="var(--ground)" stroke-width="2" />
      }
      @for (mark of drawing().marks; track $index) {
        @if (mark.name) {
          <line [attr.x1]="mark.x" [attr.x2]="mark.x" [attr.y1]="mark.lineFrom" [attr.y2]="mark.y" stroke="var(--ink-3)" />
          <text [attr.x]="mark.nameX" [attr.y]="mark.nameY" text-anchor="middle" font-size="13" font-weight="600" fill="var(--ink)">{{ mark.name }}</text>
        }
        <path [attr.d]="mark.shape" fill="var(--ink)" stroke="var(--ground)" stroke-width="1.5" />
      }
    </svg>
  `,
})
export class PriceChart {
  readonly day = input.required<PriceDay>();
  protected readonly height = HEIGHT;
  protected readonly top = TOP;
  protected readonly bottom = BOTTOM;
  protected readonly width = measuredWidth(448);
  protected readonly pointer = signal<number | null>(null);

  protected readonly right = computed(() => this.width() - RIGHT);
  private readonly minutes = computed(() => {
    const all = [...this.day().points, ...this.day().fills].map((p) => p.minute);
    return [Math.min(...all), Math.max(...all)] as const;
  });
  private readonly prices = computed(() => {
    const all = [...this.day().points.flatMap((p) => [p.low, p.high]), ...this.day().fills.map((f) => f.price)];
    return [Math.min(...all), Math.max(...all)] as const;
  });
  protected readonly x = computed(() => linear(this.minutes(), [4, this.right() - 4]));
  protected readonly y = computed(() => linear(this.prices(), [BOTTOM - 8, TOP + 12]));

  protected readonly drawing = computed(() => {
    const [points, x, y] = [this.day().points, this.x(), this.y()];
    const at = (minute: number, value: number) => `${x(minute).toFixed(1)} ${y(value).toFixed(1)}`;
    const marks = ticks(...this.prices(), 4);
    const digits = Math.max(2, ...marks.map((v) => (String(v).split('.')[1] ?? '').length));
    return {
      line: 'M' + points.map((p) => at(p.minute, p.close)).join('L'),
      band: 'M' + points.map((p) => at(p.minute, p.high)).join('L') + 'L' + [...points].reverse().map((p) => at(p.minute, p.low)).join('L') + 'Z',
      prices: marks.map((v) => ({ y: y(v), text: v.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits }) })),
      times: timeTicks(...this.minutes(), Math.max(2, Math.floor(this.right() / 76))).map((t) => ({ x: x(t.minute), text: t.text })).filter((t) => t.x > 16 && t.x < this.width() - 16),
      marks: this.day().fills.map((f) => this.mark(f)),
    };
  });
  /** The minute below the mouse. */
  protected readonly under = computed(() => {
    const at = this.pointer();
    if (at === null) return null;
    return this.day().points.reduce((best, p) => (Math.abs(this.x()(p.minute) - at) < Math.abs(this.x()(best.minute) - at) ? p : best));
  });
  protected readonly words = computed(() => {
    const { points, fills } = this.day();
    const [low, high] = this.prices();
    const range = `Price from ${points[0]?.time} to ${points.at(-1)?.time}, between ${this.price(low)} and ${this.price(high)}.`;
    return [range, ...fills.map((f) => `${f.label ? f.label + ': ' : ''}${f.side} ${f.quantity} at ${f.priceText}, ${f.time}.`)].join(' ');
  });

  protected point(event: PointerEvent): void {
    const place = (event.currentTarget as SVGElement).getBoundingClientRect();
    this.pointer.set(((event.clientX - place.left) / place.width) * this.width());
  }

  protected price(value: number): string {
    return '$' + value.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 });
  }

  /** A triangle that points up for a purchase and down for a sale. The entry is named above the line and the exit below it, so the names never cover each other. */
  private mark(f: FillMark) {
    const [x, y, up] = [this.x()(f.minute), this.y()(f.price), f.side === 'Buy'];
    const isEntry = f.label === 'Entry';
    const shape = up ? `M${x} ${y - 7}l7 12h-14z` : `M${x} ${y + 7}l7-12h-14z`;
    const name = f.label ? `${f.label} ${f.time.slice(0, 5)}` : '';
    const nameX = Math.min(this.right() - 32, Math.max(34, x));
    return { x, y, shape, name, nameX, nameY: isEntry ? 14 : BOTTOM + 14, lineFrom: isEntry ? 19 : BOTTOM + 2 };
  }
}
