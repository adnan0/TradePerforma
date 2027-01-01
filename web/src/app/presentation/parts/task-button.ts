import { Component, inject, input, signal } from '@angular/core';
import { MatButton, type MatButtonAppearance } from '@angular/material/button';
import { MatIcon } from '@angular/material/icon';
import { MatSnackBar } from '@angular/material/snack-bar';

import { asProblem } from '../../application/problem';

/** A button whose work takes a moment. It cannot be pressed twice, and a message says why when it did not work. */
@Component({
  selector: 'tp-task-button',
  imports: [MatButton, MatIcon],
  template: `
    <button [matButton]="look()" type="button" [disabled]="isBusy()" (click)="run()">
      @if (icon(); as name) {
        <mat-icon [svgIcon]="name" />
      }
      {{ isBusy() && busy() ? busy() : label() }}
    </button>
  `,
})
export class TaskButton {
  readonly label = input.required<string>();
  /** In its place while it works */
  readonly busy = input('');
  readonly icon = input<string | null>(null);
  readonly look = input<MatButtonAppearance>('filled');
  readonly task = input.required<() => Promise<void>>();
  private readonly messages = inject(MatSnackBar);
  protected readonly isBusy = signal(false);

  protected async run(): Promise<void> {
    this.isBusy.set(true);
    try {
      await this.task()();
    } catch (error) {
      this.messages.open(asProblem(error).message, 'Close');
    } finally {
      this.isBusy.set(false);
    }
  }
}
