import { Component, computed, effect, inject, untracked } from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, type ValidatorFn } from '@angular/forms';
import { MatButton, MatIconButton } from '@angular/material/button';
import { MatChipListbox, MatChipOption } from '@angular/material/chips';
import { MatDialogRef, MatDialogTitle } from '@angular/material/dialog';
import { MatIcon } from '@angular/material/icon';
import { MatProgressBar } from '@angular/material/progress-bar';
import { debounceTime, map, startWith } from 'rxjs';

import { AnalysisStore } from '../../application/analysis.store';
import { allSources, selectionOf, TICKETS } from '../../domain/performance';
import { readAmount } from '../../domain/ticket';
import { isoDay, readDay } from '../../domain/time';
import { provideDays } from '../parts/days';
import { onEscape } from '../parts/escape';
import { DayField, ManyField, TextField } from '../parts/fields';

const PAUSE = 250; // Milliseconds after the last change, before the trades are counted
const amount = (example: string): ValidatorFn => (control) => {
  const text = (control.value as string).trim();
  return !text || Number(readAmount(text)) > 0 ? null : { problem: `Must be an amount above 0, for example ${example}` };
};
const names = () => new FormControl<string[]>([], { nonNullable: true });
const day = () => new FormControl<Date | null>(null);

/** Which trades a new analysis has. At first these are all of them. */
@Component({
  selector: 'tp-analysis-dialog',
  imports: [DayField, ManyField, MatButton, MatChipListbox, MatChipOption, MatDialogTitle, MatIcon, MatIconButton, MatProgressBar, ReactiveFormsModule, TextField],
  providers: [AnalysisStore, provideDays()],
  host: { class: 'flex! max-h-[calc(100vh-48px)] flex-col' },
  templateUrl: './analysis-dialog.html',
})
export class AnalysisDialog {
  protected readonly window = inject<MatDialogRef<AnalysisDialog>>(MatDialogRef);
  protected readonly store = inject(AnalysisStore);
  protected readonly tickets = TICKETS;

  protected readonly form = new FormGroup({
    sources: names(), symbols: names(), strategies: names(), brokers: names(), start: day(), end: day(),
    startingEquity: new FormControl('', { nonNullable: true, validators: amount('100,000') }), lossLimit: new FormControl('', { nonNullable: true, validators: amount('250') }),
  });
  private readonly value = toSignal(this.form.events.pipe(startWith(null), map(() => ({ ...this.form.getRawValue(), isValid: this.form.valid }))), { requireSync: true });
  protected readonly firstDay = computed(() => readDay(this.store.choices()?.firstDay ?? ''));
  protected readonly lastDay = computed(() => readDay(this.store.choices()?.lastDay ?? ''));

  protected readonly isBackwards = computed(() => {
    const { start, end } = this.value();
    return !!start && !!end && start > end;
  });
  protected readonly canStart = computed(() => this.value().isValid && !this.isBackwards() && !this.store.isRunning() && (this.store.match()?.closed ?? 0) > 0);

  constructor() {
    onEscape(this.window, () => this.leave());
    effect(() => {
      const choices = this.store.choices();
      if (choices) untracked(() => this.form.patchValue({ sources: allSources(choices), start: this.firstDay(), end: this.lastDay() }));
    });
    this.form.valueChanges.pipe(debounceTime(PAUSE), takeUntilDestroyed()).subscribe(() => {
      const selection = this.selection();
      if (selection && this.form.valid && !this.isBackwards()) this.store.change(selection);
    });
  }

  protected async start(event: Event): Promise<void> {
    event.preventDefault();
    const selection = this.selection();
    if (selection && this.canStart() && (await this.store.start(selection))) this.window.close();
  }

  /** The Escape key closes only a window in which nothing was chosen yet. */
  private leave(): void {
    if (!this.form.dirty && !this.store.isRunning()) this.window.close();
  }

  private selection() {
    const choices = this.store.choices();
    const { start, end, startingEquity, lossLimit, ...lists } = this.form.getRawValue();
    return choices && selectionOf({
      ...lists, start: start && isoDay(start), end: end && isoDay(end), startingEquity: readAmount(startingEquity), lossLimit: readAmount(lossLimit),
    }, choices);
  }
}
