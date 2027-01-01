import { Component, input, output } from '@angular/core';
import { MatButton } from '@angular/material/button';
import { MatIcon } from '@angular/material/icon';

import type { Notice } from '../../domain/trade';

/** Something did not work: why, and what to do about it. */
@Component({
  selector: 'tp-problem',
  imports: [MatButton, MatIcon],
  host: { class: 'block' },
  template: `
    <div class="flex gap-3 rounded-[10px] bg-wash-2 px-4 py-3.5" role="alert">
      <mat-icon svgIcon="flag" class="size-[18px]! shrink-0 text-review-mark!" />
      <div class="min-w-0 flex-1">
        <p>{{ problem().message }}</p>
        @for (reason of problem().reasons; track $index) {
          <p class="mt-1 text-small text-ink-3">{{ reason }}</p>
        }
        @if (canTryAgain()) {
          <button matButton="outlined" class="mt-2.5!" (click)="tryAgain.emit()"><mat-icon svgIcon="refresh" />Try again</button>
        }
      </div>
    </div>
  `,
})
export class ProblemNotice {
  readonly problem = input.required<Notice>();
  readonly canTryAgain = input(true);
  readonly tryAgain = output();
}
