import { Component, input, model } from '@angular/core';
import { MatCheckbox } from '@angular/material/checkbox';
import { MatIcon } from '@angular/material/icon';

import type { Point } from '../../domain/trade';
import { Level } from '../parts/trade-parts';

export interface Count {
  readonly value: number;
  readonly label: string;
  readonly level: Point['level'];
}

/** What a check found, as large figures. */
@Component({
  selector: 'tp-counts',
  imports: [Level],
  host: { class: 'grid grid-cols-2 gap-x-5 gap-y-3.5' },
  template: `
    @for (count of counts(); track count.label) {
      <div>
        <p class="num text-main font-semibold tracking-[-0.015em]">{{ count.value.toLocaleString('en-US') }}</p>
        <p class="flex items-center gap-[7px] text-small text-ink-2"><tp-level [level]="count.level" />{{ count.label }}</p>
      </div>
    }
  `,
})
export class Counts {
  readonly counts = input.required<readonly Count[]>();
}

/** A choice with what it means below it. */
@Component({
  selector: 'tp-option',
  imports: [MatCheckbox],
  host: { class: 'block' },
  template: `
    <mat-checkbox class="option-box" [checked]="checked()" (change)="checked.set($event.checked)">
      {{ label() }}
      @if (hint()) {
        <span class="block text-small text-ink-3">{{ hint() }}</span>
      }
    </mat-checkbox>
  `,
})
export class Option {
  readonly label = input.required<string>();
  readonly hint = input('');
  readonly checked = model.required<boolean>();
}

/** Something to know or to decide before the import. */
@Component({
  selector: 'tp-note',
  imports: [MatIcon],
  host: { class: 'flex gap-3 rounded-[10px] bg-wash-2 px-4 py-3.5' },
  template: `
    <mat-icon [svgIcon]="isImportant() ? 'flag' : 'info'" class="size-[18px]! shrink-0" [class]="isImportant() ? 'text-review-mark!' : 'text-plum!'" />
    <div class="min-w-0 flex-1"><ng-content /></div>
  `,
})
export class Note {
  readonly isImportant = input(true);
}
