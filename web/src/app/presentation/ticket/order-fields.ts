import { Component, computed, input } from '@angular/core';
import { toObservable, toSignal } from '@angular/core/rxjs-interop';
import { FormControl, ReactiveFormsModule } from '@angular/forms';
import { MatButtonToggle, MatButtonToggleGroup } from '@angular/material/button-toggle';
import { map, startWith, switchMap } from 'rxjs';

import type { Choice } from '../../domain/figures';
import type { Algorithm, AlgorithmSetting } from '../../domain/session';
import { needsLimit, needsStop } from '../../domain/ticket';
import { ChoiceField, MomentField, TextField } from '../parts/fields';
import type { OrderForm } from './ticket-form';

/** How one order was worked, and how it was filled. */
@Component({
  selector: 'tp-order-fields',
  imports: [ChoiceField, MatButtonToggle, MatButtonToggleGroup, MomentField, ReactiveFormsModule, TextField],
  host: { class: 'flex flex-col gap-[18px]' },
  template: `
    <fieldset class="flex flex-col gap-3.5 border-t border-line pt-4">
      <legend class="float-left w-full font-semibold">{{ prefix() ? prefix() + ': how it was worked' : 'How the order was worked' }}</legend>
      <div class="flex flex-wrap items-center gap-3">
        <mat-button-toggle-group [formControl]="form().controls.execution" aria-label="Execution" hideSingleSelectionIndicator>
          <mat-button-toggle value="algorithm">Algorithm</mat-button-toggle>
          <mat-button-toggle value="manual">Manual</mat-button-toggle>
        </mat-button-toggle-group>
        @if (!algorithm()) {
          <span class="text-small text-ink-3">A person decided on the trade.</span>
        }
      </div>
      @if (algorithm(); as a) {
        <div class="grid grid-cols-[repeat(auto-fit,minmax(min(176px,100%),1fr))] gap-x-3.5 gap-y-4">
          <tp-choice-field label="Algorithm" [control]="form().controls.algorithm" [options]="algorithms()" />
          @for (s of a.settings; track s.name) {
            @if (s.kind === 'CHOICE') {
              <tp-choice-field [label]="s.label" [control]="setting(s)" [options]="choices(s)" empty="Not recorded" [help]="s.help" />
            } @else {
              <tp-text-field [label]="s.label" [control]="setting(s)" [isClock]="s.kind === 'TIME'" [isAmount]="s.kind !== 'TIME' && s.kind !== 'TEXT'" [help]="s.help" />
            }
          }
        </div>
        <p class="text-small text-ink-3">{{ a.text }} {{ required() ? required() + ' is required, the other fields are optional.' : 'All fields are optional.' }}</p>
      }
    </fieldset>

    <fieldset class="flex flex-col gap-3.5 border-t border-line pt-4">
      <legend class="float-left w-full font-semibold">{{ prefix() ? prefix() + ': order and fill' : 'Order and fill' }}</legend>
      <div class="grid grid-cols-3 gap-x-3.5 gap-y-4 max-sm:grid-cols-1">
        <tp-moment-field class="col-span-2 max-sm:col-span-1" label="Order time" [control]="form().controls.orderTime" help="New York time. Without it, slippage cannot be measured." />
        <tp-choice-field label="Order type" [control]="form().controls.orderType" [options]="orderTypes()" />
        <tp-moment-field class="col-span-2 max-sm:col-span-1" label="Fill time" [control]="form().controls.filledAt" help="New York time" />
        <tp-text-field label="Fill price" [isAmount]="true" [control]="form().controls.price" />
        @if (hasLimit()) {
          <tp-text-field label="Limit price" [isAmount]="true" [control]="form().controls.limitPrice" />
        }
        @if (hasStop()) {
          <tp-text-field label="Stop price" [isAmount]="true" [control]="form().controls.stopPrice" />
        }
        <tp-text-field
          label="Fees in USD"
          [isAmount]="true"
          [control]="form().controls.fees"
          help="Leave this empty if you do not know the fees. The result is then shown gross."
        />
        <tp-text-field
          label="Execution ID"
          placeholder="Optional"
          [control]="form().controls.execId"
          help="With the ID from your broker, the fill is not counted twice if you import the broker's log later."
        />
      </div>
    </fieldset>
  `,
})
export class OrderFields {
  readonly form = input.required<OrderForm>();
  readonly algorithms = input.required<readonly Algorithm[]>();
  readonly orderTypes = input.required<readonly Choice[]>();
  /** `Closing order`, when the ticket has two */
  readonly prefix = input('');

  private readonly value = toSignal(toObservable(this.form).pipe(switchMap((f) => f.valueChanges.pipe(startWith(null), map(() => f.getRawValue())))));
  protected readonly algorithm = computed(() => {
    const value = this.value();
    return value?.execution === 'algorithm' ? (this.algorithms().find((a) => a.code === value.algorithm) ?? null) : null;
  });
  protected readonly required = computed(() => this.algorithm()?.settings.find((s) => s.required)?.label ?? '');
  protected readonly hasLimit = computed(() => needsLimit(this.value()?.orderType ?? '1'));
  protected readonly hasStop = computed(() => needsStop(this.value()?.orderType ?? '1'));

  protected setting(s: AlgorithmSetting): FormControl<string> {
    return this.form().controls.settings.controls[s.name]!;
  }

  protected choices(s: AlgorithmSetting): Choice[] {
    return s.choices.map((x) => ({ code: x, name: x }));
  }
}
