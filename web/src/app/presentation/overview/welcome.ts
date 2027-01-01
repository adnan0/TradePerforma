import { Component, inject, signal } from '@angular/core';
import { FormControl, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButton } from '@angular/material/button';
import { MatCheckbox } from '@angular/material/checkbox';
import { MatError, MatFormField, MatHint } from '@angular/material/form-field';
import { MatIcon } from '@angular/material/icon';
import { MatInput } from '@angular/material/input';

import { asProblem } from '../../application/problem';
import { SessionStore } from '../../application/session.store';

/** The first visit: there is no session yet. The next step after it is the import. */
@Component({
  selector: 'tp-welcome',
  imports: [MatButton, MatCheckbox, MatError, MatFormField, MatHint, MatIcon, MatInput, ReactiveFormsModule],
  host: { class: 'flex flex-1 flex-wrap items-stretch' },
  template: `
    <section class="flex min-w-0 flex-[999_1_560px] flex-col justify-center p-[72px] max-lg:p-10 max-sm:px-[18px] max-sm:py-9">
      <h1 class="max-w-[560px] text-[40px]! leading-[46px]! tracking-[-0.02em]! text-balance max-sm:text-[30px]! max-sm:leading-9!">Create your first session</h1>
      <p class="mt-4 max-w-[540px] text-[16px] leading-[26px] text-ink-2">
        Import the trades you have made. TRADE PERFORMER measures how well they were executed, shows which ones to look at, and answers your questions with figures you can check.
      </p>
      <form class="mt-9 flex max-w-[460px] flex-col items-start gap-5" (submit)="save($event)">
        <div class="w-full">
          <label for="first-session" class="mb-1.5 block text-small font-medium text-ink-2">Session name</label>
          <mat-form-field>
            <input matInput id="first-session" [formControl]="name" placeholder="Q1 execution review" maxlength="120" autocomplete="off" />
            <mat-hint>A session keeps one set of trades and its results together, for example a month, an account, or a strategy.</mat-hint>
            <mat-error>{{ problem() || 'Give the session a name.' }}</mat-error>
          </mat-form-field>
        </div>
        <mat-checkbox class="-ml-2" [formControl]="isPractice">Simulated trading <span class="ml-1 text-ink-3">Marks every result as simulated</span></mat-checkbox>
        <button matButton="filled" type="submit" class="h-[46px]! px-[22px]! text-[15px]!" [disabled]="isSaving()">Create session</button>
      </form>
    </section>
    <aside class="flex min-w-0 flex-[1_1_440px] flex-col justify-center gap-14 bg-deep px-12 py-[72px] text-deep-ink max-sm:gap-9 max-sm:px-[18px] max-sm:py-9" aria-label="How it works">
      <svg class="w-full max-sm:max-h-[150px]" viewBox="0 0 420 250" role="img" aria-label="A rising line that ends in a dot">
        <path d="M10 206 128 104 216 160 372 40" fill="none" stroke="var(--deep-line)" stroke-width="12" stroke-linecap="round" stroke-linejoin="round" />
        <circle cx="384" cy="31" r="24" fill="var(--deep-ink)" />
      </svg>
      <ol class="flex flex-col gap-[22px]">
        @for (step of steps; track step.name) {
          <li class="grid grid-cols-[24px_minmax(0,1fr)] gap-x-3.5">
            <mat-icon [svgIcon]="step.icon" class="size-[21px]!" />
            <div><h3>{{ step.name }}</h3><p class="text-deep-ink-2">{{ step.text }}</p></div>
          </li>
        }
      </ol>
    </aside>
  `,
})
export class Welcome {
  private readonly session = inject(SessionStore);
  protected readonly name = new FormControl('', { nonNullable: true, validators: [Validators.required, Validators.pattern(/\S/)] });
  protected readonly isPractice = new FormControl(false, { nonNullable: true });
  protected readonly isSaving = signal(false);
  protected readonly problem = signal('');
  protected readonly steps = [
    { icon: 'import', name: 'Import', text: 'A CSV, JSON, or FIX file, or trades that you enter by hand. You see every row before it is stored.' },
    { icon: 'performance', name: 'Measure', text: 'P&L, slippage, timing, and drawdown, by strategy, broker, and time of day.' },
    { icon: 'assistant', name: 'Ask', text: 'Plain answers, in which every figure is checked against your results.' },
  ];

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    this.name.markAsTouched();
    if (this.name.invalid || this.isSaving()) return;
    this.isSaving.set(true);
    try {
      await this.session.create(this.name.value, this.isPractice.value, '/import');
    } catch (error) {
      this.problem.set(asProblem(error).message);
      this.name.setErrors({ refused: true });
    } finally {
      this.isSaving.set(false);
    }
  }
}
