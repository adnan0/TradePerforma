import { Component, computed, effect, ElementRef, input, type Signal, untracked, viewChild } from '@angular/core';
import { takeUntilDestroyed, toObservable, toSignal } from '@angular/core/rxjs-interop';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { MatAutocomplete, MatAutocompleteTrigger } from '@angular/material/autocomplete';
import { MatDatepicker, MatDatepickerInput, MatDatepickerToggle, MatDatepickerToggleIcon } from '@angular/material/datepicker';
import { MatError, MatFormField, MatHint, MatSuffix } from '@angular/material/form-field';
import { MatIcon } from '@angular/material/icon';
import { MatInput } from '@angular/material/input';
import { MatOption, MatSelect, MatSelectTrigger } from '@angular/material/select';
import { map, merge, startWith, switchMap } from 'rxjs';

import type { Choice } from '../../domain/figures';
import { choiceText } from '../../domain/performance';
import { dayText, isoDay, joinMoment, readClock, readDay, splitMoment } from '../../domain/time';
import { Meaning } from './trade-parts';

let count = 0;

/** What stands in a field and what is wrong with it, as a signal. The problem is shown once the user has left the field. */
const stateOf = (control: Signal<FormControl<string>>) =>
  toSignal(
    toObservable(control).pipe(
      switchMap((c) => c.events.pipe(startWith(null), map(() => ({ value: c.value, problem: (c.errors?.['problem'] as string | undefined) ?? null, wasLeft: c.touched })))),
    ),
  );

/** `9:35` becomes `09:35`. A text that is no time stays as it is. */
function tidyClock(control: FormControl<string>): void {
  const clock = readClock(control.value);
  if (clock && clock !== control.value) control.setValue(clock);
}

/** A field with its name above it, its hint, and its problem below it. With `options` it suggests names, and other names are possible as well. */
@Component({
  selector: 'tp-text-field',
  imports: [MatAutocomplete, MatAutocompleteTrigger, MatError, MatFormField, MatHint, MatInput, MatOption, Meaning, ReactiveFormsModule],
  host: { class: 'block min-w-0' },
  template: `
    <div class="mb-1.5 flex h-[18px] items-center gap-1.5">
      <label class="text-small font-medium text-ink-2" [for]="id">{{ label() }}</label>
      @if (help()) {
        <tp-meaning [text]="help()" />
      }
    </div>
    <mat-form-field>
      <input
        matInput
        class="num"
        autocomplete="off"
        spellcheck="false"
        [id]="id"
        maxlength="200"
        [formControl]="control()"
        [placeholder]="isClock() ? '09:35' : placeholder()"
        [attr.inputmode]="isAmount() ? 'decimal' : null"
        (blur)="isClock() && tidyClock(control())"
        [matAutocomplete]="names"
        [matAutocompleteDisabled]="!options().length"
      />
      @if (problem(); as text) {
        <mat-error>{{ text }}</mat-error>
      }
      @if (hint()) {
        <mat-hint>{{ hint() }}</mat-hint>
      }
    </mat-form-field>
    <mat-autocomplete #names="matAutocomplete">
      @for (name of matching(); track name) {
        <mat-option [value]="name">{{ name }}</mat-option>
      }
    </mat-autocomplete>
  `,
})
export class TextField {
  readonly label = input.required<string>();
  readonly control = input.required<FormControl<string>>();
  readonly isAmount = input(false);
  /** A time of the day */
  readonly isClock = input(false);
  readonly placeholder = input('');
  readonly hint = input('');
  readonly help = input('');
  readonly options = input<readonly string[]>([]);
  protected readonly id = `field-${++count}`;
  protected readonly tidyClock = tidyClock;

  private readonly state = stateOf(this.control);
  protected readonly problem = computed(() => this.state()?.problem ?? null);
  protected readonly matching = computed(() => {
    const typed = (this.state()?.value ?? '').toLowerCase();
    return this.options().filter((x) => x.toLowerCase().includes(typed) && x.toLowerCase() !== typed);
  });
}

/** One of a few choices. */
@Component({
  selector: 'tp-choice-field',
  imports: [MatFormField, MatOption, MatSelect, Meaning, ReactiveFormsModule],
  host: { class: 'block min-w-0' },
  template: `
    <div class="mb-1.5 flex h-[18px] items-center gap-1.5">
      <span class="text-small font-medium text-ink-2" [id]="id">{{ label() }}</span>
      @if (help()) {
        <tp-meaning [text]="help()" />
      }
    </div>
    <mat-form-field>
      <mat-select [formControl]="$any(control())" [aria-labelledby]="id">
        @if (empty()) {
          <mat-option value="">{{ empty() }}</mat-option>
        }
        @for (o of options(); track o.code) {
          <mat-option [value]="o.code">{{ o.name }}</mat-option>
        }
      </mat-select>
    </mat-form-field>
  `,
})
export class ChoiceField {
  readonly label = input.required<string>();
  readonly control = input.required<FormControl>();
  readonly options = input.required<readonly Choice[]>();
  /** The name of the choice that means nothing was recorded */
  readonly empty = input('');
  readonly help = input('');
  protected readonly id = `choice-${++count}`;
}

/** Any number of choices. None means all, and the field says so. */
@Component({
  selector: 'tp-many-field',
  imports: [MatFormField, MatOption, MatSelect, MatSelectTrigger, ReactiveFormsModule],
  host: { class: 'block min-w-0' },
  template: `
    <div class="mb-1.5 flex h-[18px] items-center justify-between gap-1.5">
      <span class="text-small font-medium text-ink-2" [id]="id">{{ label() }}</span>
      @if (chosen().length) {
        <button type="button" class="cursor-pointer rounded text-small font-medium text-plum hover:text-plum-strong" (click)="control().setValue([])">All<span class="sr-only"> {{ words() }}</span></button>
      }
    </div>
    <mat-form-field>
      <mat-select multiple [formControl]="$any(control())" [placeholder]="text()" [aria-labelledby]="id">
        <mat-select-trigger>{{ text() }}</mat-select-trigger>
        @for (o of options(); track o) {
          <mat-option [value]="o">{{ o }}</mat-option>
        }
      </mat-select>
    </mat-form-field>
  `,
})
export class ManyField {
  readonly label = input.required<string>();
  readonly control = input.required<FormControl<string[]>>();
  readonly options = input.required<readonly string[]>();
  /** For example `symbols` */
  readonly words = input.required<string>();
  protected readonly id = `many-${++count}`;
  protected readonly chosen = toSignal(toObservable(this.control).pipe(switchMap((c) => c.valueChanges.pipe(startWith(c.value), map(() => c.value)))), { initialValue: [] });
  protected readonly text = computed(() => choiceText(this.chosen(), this.options(), this.words()));
}

/** A day from the calendar, between two others. Nothing means no limit. */
@Component({
  selector: 'tp-day-field',
  imports: [MatDatepicker, MatDatepickerInput, MatDatepickerToggle, MatDatepickerToggleIcon, MatError, MatFormField, MatIcon, MatInput, MatSuffix, ReactiveFormsModule],
  host: { class: 'block min-w-0' },
  template: `
    <label class="mb-1.5 flex h-[18px] items-center text-small font-medium text-ink-2" [for]="id">{{ label() }}</label>
    <mat-form-field>
      <input matInput class="num" placeholder="No limit" autocomplete="off" [id]="id" [formControl]="control()" [matDatepicker]="calendar" [min]="min()" [max]="max()" />
      <mat-datepicker-toggle matIconSuffix [for]="calendar"><mat-icon matDatepickerToggleIcon svgIcon="calendar" /></mat-datepicker-toggle>
      <mat-datepicker #calendar />
      <!-- Shown by the form field once the day is wrong and the user has left the field -->
      <mat-error>{{ problem() }}</mat-error>
    </mat-form-field>
  `,
})
export class DayField {
  readonly label = input.required<string>();
  readonly control = input.required<FormControl<Date | null>>();
  readonly min = input<Date | null>(null);
  readonly max = input<Date | null>(null);
  protected readonly id = `day-${++count}`;
  private readonly errors = toSignal(toObservable(this.control).pipe(switchMap((c) => c.events.pipe(startWith(null), map(() => c.errors)))));
  protected readonly problem = computed(() => {
    const [errors, min, max] = [this.errors(), this.min(), this.max()];
    if (!errors) return '';
    return errors['matDatepickerParse'] || !min || !max ? 'Write a day, for example 11 Dec 2026' : `Your trades are from ${dayText(min)} to ${dayText(max)}`;
  });
}

/** A day from the calendar, and a time of New York with its seconds. Together they are one entry, for example `2026-12-11T09:35:02`. */
@Component({
  selector: 'tp-moment-field',
  imports: [MatDatepicker, MatDatepickerInput, MatDatepickerToggle, MatDatepickerToggleIcon, MatFormField, MatIcon, MatInput, MatSuffix, Meaning, ReactiveFormsModule],
  host: { class: 'block min-w-0', role: 'group', '[attr.aria-label]': 'label()', '[attr.aria-describedby]': 'problem() ? id : null' },
  template: `
    <div class="mb-1.5 flex h-[18px] items-center gap-1.5">
      <span class="text-small font-medium text-ink-2">{{ label() }}</span>
      @if (help()) {
        <tp-meaning [text]="help()" />
      }
    </div>
    <div class="grid grid-cols-[minmax(0,5fr)_minmax(0,4fr)] gap-2">
      <mat-form-field>
        <input matInput #typed class="num" placeholder="11 Dec 2026" autocomplete="off" [formControl]="day" [matDatepicker]="calendar" [attr.aria-label]="label() + ', date'" (blur)="leave()" />
        <mat-datepicker-toggle matIconSuffix [for]="calendar"><mat-icon matDatepickerToggleIcon svgIcon="calendar" /></mat-datepicker-toggle>
        <mat-datepicker #calendar />
      </mat-form-field>
      <mat-form-field>
        <input matInput class="num" placeholder="09:35:02" autocomplete="off" maxlength="12" [formControl]="clock" [attr.aria-label]="label() + ', time'" (blur)="tidyClock(clock); leave()" />
      </mat-form-field>
    </div>
    @if (problem(); as text) {
      <p class="pt-1 text-small text-loss" aria-live="polite" [id]="id">{{ text }}</p>
    }
  `,
})
export class MomentField {
  readonly label = input.required<string>();
  readonly control = input.required<FormControl<string>>();
  readonly help = input('');
  protected readonly id = `moment-${++count}`;
  protected readonly day = new FormControl<Date | null>(null);
  protected readonly clock = new FormControl('', { nonNullable: true });
  protected readonly tidyClock = tidyClock;
  private readonly typed = viewChild.required<ElementRef<HTMLInputElement>>('typed');

  private readonly state = stateOf(this.control);
  protected readonly problem = computed(() => (this.state()?.wasLeft ? (this.state()?.problem ?? null) : null));

  constructor() {
    effect(() => {
      const [day, clock] = splitMoment(this.control().value);
      untracked(() => {
        this.day.setValue(readDay(day), { emitEvent: false });
        this.clock.setValue(clock, { emitEvent: false });
      });
    });
    merge(this.day.valueChanges, this.clock.valueChanges)
      .pipe(takeUntilDestroyed())
      .subscribe(() => this.join());
    // Both fields get the red line of the entry
    effect(() => {
      const problem = this.problem();
      untracked(() => {
        for (const field of [this.day, this.clock]) field.setErrors(problem ? { problem } : null);
      });
    });
  }

  protected leave(): void {
    // A date that cannot be read changes no value, but it has to be reported
    this.join();
    this.control().markAsTouched();
  }

  private join(): void {
    const day = this.day.value ? isoDay(this.day.value) : this.typed().nativeElement.value.trim() ? '?' : '';
    const text = joinMoment(day, this.clock.value);
    if (text === this.control().value) return;
    this.control().setValue(text);
    this.control().markAsDirty();
  }
}
