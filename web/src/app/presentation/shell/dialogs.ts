import { Component, inject, signal } from '@angular/core';
import { FormControl, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButton } from '@angular/material/button';
import { MatCheckbox } from '@angular/material/checkbox';
import { MAT_DIALOG_DATA, MatDialogActions, MatDialogContent, MatDialogRef, MatDialogTitle } from '@angular/material/dialog';
import { MatError, MatFormField } from '@angular/material/form-field';
import { MatInput } from '@angular/material/input';

import { asProblem } from '../../application/problem';
import { SessionStore } from '../../application/session.store';

@Component({
  selector: 'tp-new-session',
  imports: [MatButton, MatCheckbox, MatDialogActions, MatDialogContent, MatDialogTitle, MatError, MatFormField, MatInput, ReactiveFormsModule],
  template: `
    <form (submit)="save($event)">
      <h2 mat-dialog-title>New session</h2>
      <mat-dialog-content class="flex! flex-col gap-4 px-7!">
        <p class="text-ink-2">A session keeps one set of trades and its results together, for example a month, an account, or a strategy.</p>
        <div>
          <label for="session-name" class="mb-1.5 block text-small font-medium text-ink-2">Name</label>
          <mat-form-field>
            <input matInput id="session-name" [formControl]="name" placeholder="Q1 execution review" maxlength="120" autocomplete="off" cdkFocusInitial />
            <mat-error>{{ problem() || 'Give the session a name.' }}</mat-error>
          </mat-form-field>
        </div>
        <mat-checkbox class="-ml-2" [formControl]="isPractice">Simulated trading. Every result is then marked as simulated.</mat-checkbox>
      </mat-dialog-content>
      <mat-dialog-actions class="gap-2 px-7! pb-6!">
        <button matButton="outlined" type="button" (click)="window.close()">Cancel</button>
        <button matButton="filled" type="submit" [disabled]="isSaving()">Create session</button>
      </mat-dialog-actions>
    </form>
  `,
})
export class NewSessionDialog {
  protected readonly window = inject<MatDialogRef<NewSessionDialog, boolean>>(MatDialogRef);
  private readonly session = inject(SessionStore);
  protected readonly name = new FormControl('', { nonNullable: true, validators: [Validators.required, Validators.pattern(/\S/)] });
  protected readonly isPractice = new FormControl(false, { nonNullable: true });
  protected readonly isSaving = signal(false);
  protected readonly problem = signal('');

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    this.name.markAsTouched();
    if (this.name.invalid || this.isSaving()) return;
    this.isSaving.set(true);
    try {
      await this.session.create(this.name.value, this.isPractice.value);
      this.window.close(true);
    } catch (error) {
      this.problem.set(asProblem(error).message);
      this.name.setErrors({ refused: true });
    } finally {
      this.isSaving.set(false);
    }
  }
}

export interface Question {
  readonly title: string;
  readonly text: string;
  readonly yes: string;
  /** Does what was asked. The window stays open and shows why when it did not work. */
  readonly run: () => Promise<void>;
}

/** Asks before something is deleted. The safe answer has the focus. */
@Component({
  selector: 'tp-confirm',
  imports: [MatButton, MatDialogActions, MatDialogContent, MatDialogTitle],
  template: `
    <h2 mat-dialog-title>{{ question.title }}</h2>
    <mat-dialog-content class="px-7!">
      <p class="text-ink-2">{{ question.text }}</p>
      @if (problem()) {
        <p class="mt-3 text-loss" role="alert">{{ problem() }}</p>
      }
    </mat-dialog-content>
    <mat-dialog-actions class="gap-2 px-7! pb-6!">
      <button matButton="outlined" (click)="window.close(false)" cdkFocusInitial>Cancel</button>
      <button matButton="filled" class="danger-button" [disabled]="isRunning()" (click)="run()">{{ question.yes }}</button>
    </mat-dialog-actions>
  `,
})
export class ConfirmDialog {
  protected readonly window = inject<MatDialogRef<ConfirmDialog, boolean>>(MatDialogRef);
  protected readonly question = inject<Question>(MAT_DIALOG_DATA);
  protected readonly isRunning = signal(false);
  protected readonly problem = signal('');

  protected async run(): Promise<void> {
    this.isRunning.set(true);
    try {
      await this.question.run();
      this.window.close(true);
    } catch (error) {
      this.problem.set(asProblem(error).message);
    } finally {
      this.isRunning.set(false);
    }
  }
}
