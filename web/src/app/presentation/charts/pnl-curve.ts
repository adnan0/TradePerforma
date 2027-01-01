import { Component, computed, input, model } from '@angular/core';

import { curveMarks, dayOfTrade, type PnlCurve } from '../../domain/overview';
import { linear, ticks } from '../../domain/scale';
import { measuredWidth } from './measured-width';

const LEFT = 62; // For the amounts
const RIGHT = 14;
const TOP = 30; // For the name of the highest point
const BELOW = 26; // For the months, or for the name of the lowest point

/** The running total of the results, one step for each closed trade. The line starts at zero. The drawdown stands below it in the same way, without the months. */
@Component({
  selector: 'tp-pnl-curve',
  host: { class: 'block' },
  template: `
    <svg
      class="num block w-full touch-pan-y"
      [attr.viewBox]="'0 0 ' + width() + ' ' + height()"
      [attr.height]="height()"
      role="img"
      [attr.aria-label]="curve().words"
      (pointermove)="point($event)"
      (pointerleave)="pointer.set(null)"
    >
      @for (line of drawing().amounts; track line.text) {
        <line [attr.x1]="left" [attr.x2]="right()" [attr.y1]="line.y" [attr.y2]="line.y" [attr.stroke]="line.isZero ? 'var(--line-2)' : 'var(--line)'" />
        <text [attr.x]="left - 10" [attr.y]="line.y + 4.5" text-anchor="end" font-size="13" fill="var(--ink-3)">{{ line.text }}</text>
      }
      @for (month of drawing().months; track month.x) {
        @if (!$first) {
          <line [attr.x1]="month.x" [attr.x2]="month.x" [attr.y1]="bottom()" [attr.y2]="bottom() + 6" stroke="var(--line-2)" />
        }
        <text [attr.x]="month.x" [attr.y]="height() - 4" font-size="13" fill="var(--ink-3)">{{ month.text }}</text>
      }
      <path [attr.d]="drawing().area" fill="var(--series)" fill-opacity="0.1" />
      <path [attr.d]="drawing().line" fill="none" stroke="var(--series)" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" />
      @if (drawing().mark; as top) {
        <circle [attr.cx]="top.x" [attr.cy]="top.y" r="4" fill="var(--ground)" stroke="var(--series)" stroke-width="2" />
        @if (!under()) {
          <text [attr.x]="top.textX" [attr.y]="isDrawdown() ? top.y + 20 : top.y - 5" [attr.text-anchor]="top.anchor" font-size="13" font-weight="600" fill="var(--ink)">{{ top.text }}</text>
        }
      }
      @if (!isDrawdown()) {
        <circle [attr.cx]="drawing().end.x" [attr.cy]="drawing().end.y" r="5.5" fill="var(--series)" stroke="var(--ground)" stroke-width="2" />
      }
      @if (under(); as day) {
        <line [attr.x1]="day.x" [attr.x2]="day.x" [attr.y1]="6" [attr.y2]="bottom()" stroke="var(--ink-3)" />
        <circle [attr.cx]="day.x" [attr.cy]="day.y" r="5" fill="var(--series)" stroke="var(--ground)" stroke-width="2" />
        <text
          class="under"
          [attr.x]="day.textX"
          [attr.y]="isDrawdown() ? height() - 6 : 18"
          [attr.text-anchor]="day.anchor"
          font-size="13"
          font-weight="600"
          fill="var(--ink)"
          stroke="var(--ground)"
          stroke-width="5"
          stroke-linejoin="round"
          paint-order="stroke"
        >{{ day.text }}</text>
      }
    </svg>
  `,
})
export class PnlCurveChart {
  readonly curve = input.required<PnlCurve>();
  readonly isDrawdown = input(false);
  /** Two charts of the same width can share it, so that both show the same day */
  readonly pointer = model<number | null>(null);
  protected readonly left = LEFT;
  protected readonly width = measuredWidth(760);
  protected readonly height = computed(() => (this.isDrawdown() ? 160 : this.width() < 560 ? 200 : 268));
  protected readonly right = computed(() => this.width() - RIGHT);
  protected readonly bottom = computed(() => this.height() - BELOW);

  private readonly amounts = computed(() => [Math.min(0, ...this.curve().totals), Math.max(0, ...this.curve().totals)] as const);
  private readonly x = computed(() => linear([0, this.curve().totals.length], [LEFT, this.right()]));
  private readonly y = computed(() => linear(this.amounts(), [this.bottom(), this.isDrawdown() ? 10 : TOP]));

  protected readonly drawing = computed(() => {
    const { totals, days, mark } = this.curve();
    const [x, y] = [this.x(), this.y()];
    const line = 'M' + [0, ...totals].map((total, i) => `${x(i).toFixed(1)} ${y(total).toFixed(1)}`).join('L');
    const months = this.isDrawdown() ? [] : curveMarks(days, Math.max(2, Math.floor((this.right() - LEFT) / 84)));
    return {
      line,
      area: `${line}L${x(totals.length).toFixed(1)} ${y(0).toFixed(1)}L${x(0).toFixed(1)} ${y(0).toFixed(1)}Z`,
      amounts: ticks(...this.amounts(), this.isDrawdown() ? 3 : 4).map((v) => ({ y: y(v), isZero: v === 0, text: amountText(v) })),
      months: apart(months.map((m) => ({ x: x(m.trade), text: m.text })), this.right()),
      mark: mark && { ...this.beside(x(mark.trade)), y: y(totals[mark.trade - 1]!), text: mark.text },
      end: { x: x(totals.length), y: y(totals.at(-1) ?? 0) },
    };
  });

  /** The day below the mouse, at its last trade. */
  protected readonly under = computed(() => {
    const at = this.pointer();
    if (at === null) return null;
    const { totals, days } = this.curve();
    const day = dayOfTrade(days, linear([LEFT, this.right()], [0, totals.length])(at));
    return day && { ...this.beside(this.x()(day.trades)), y: this.y()(totals[day.trades - 1]!), text: day.text };
  });

  protected point(event: PointerEvent): void {
    const place = (event.currentTarget as SVGElement).getBoundingClientRect();
    this.pointer.set(((event.clientX - place.left) / place.width) * this.width());
  }

  /** A text stands on the side where it has room. */
  private beside(x: number): { readonly x: number; readonly textX: number; readonly anchor: 'start' | 'end' } {
    const isRight = x > (LEFT + this.right()) / 2;
    return { x, textX: isRight ? x - 9 : x + 9, anchor: isRight ? 'end' : 'start' };
  }
}

/** Names that have room before the next one and before the edge. */
function apart(marks: readonly { readonly x: number; readonly text: string }[], edge: number) {
  const width = (text: string) => text.length * 8 + 8;
  return marks.reduceRight<{ readonly x: number; readonly text: string }[]>((kept, m) => (m.x + width(m.text) <= (kept[0]?.x ?? edge + 8) ? [m, ...kept] : kept), []);
}

function amountText(value: number): string {
  const digits = Number.isInteger(value) ? 0 : 2;
  return `${value < 0 ? '−' : ''}$${Math.abs(value).toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
}
