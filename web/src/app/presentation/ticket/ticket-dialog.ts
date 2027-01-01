import { Component, computed, effect, inject, signal, untracked } from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { ReactiveFormsModule } from '@angular/forms';
import { MatButton, MatIconButton } from '@angular/material/button';
import { MatButtonToggle, MatButtonToggleGroup } from '@angular/material/button-toggle';
import { MatCheckbox } from '@angular/material/checkbox';
import { MAT_DIALOG_DATA, MatDialogRef, MatDialogTitle } from '@angular/material/dialog';
import { MatIcon } from '@angular/material/icon';
import { MatSlideToggle } from '@angular/material/slide-toggle';
import { MatTab, MatTabGroup } from '@angular/material/tabs';
import { debounceTime, map, startWith } from 'rxjs';

import { SessionStore } from '../../application/session.store';
import { TicketStore } from '../../application/ticket.store';
import { NOT_RECORDED } from '../../domain/blotter-table';
import { sameName } from '../../domain/ticket';
import type { ClosingTicket } from '../../domain/trade';
import { provideDays } from '../parts/days';
import { onEscape } from '../parts/escape';
import { TextField } from '../parts/fields';
import { RecordFields } from '../parts/record-fields';
import { OrderFields } from './order-fields';
import { markProblems, readForm, ticketForm } from './ticket-form';

export interface TicketWindow {
  /** The open position that the ticket closes */
  readonly closes: ClosingTicket | null;
  readonly brokers: readonly string[];
  readonly strategies: readonly string[];
}

const PAUSE = 250; // Milliseconds after the last key, before the entries are checked

/** A trade that was already filled. Beside the form stand the FIX messages that it is stored as. */
@Component({
  selector: 'tp-ticket',
  imports: [
    MatButton, MatButtonToggle, MatButtonToggleGroup, MatCheckbox, MatDialogTitle, MatIcon, MatIconButton, MatSlideToggle, MatTab, MatTabGroup, OrderFields, ReactiveFormsModule,
    RecordFields, TextField,
  ],
  providers: [TicketStore, provideDays()],
  templateUrl: './ticket-dialog.html',
  host: { class: 'flex! max-h-[calc(100vh-48px)] flex-col' },
})
export class TicketDialog {
  protected readonly window = inject<MatDialogRef<TicketDialog, string>>(MatDialogRef);
  protected readonly data = inject<TicketWindow>(MAT_DIALOG_DATA);
  protected readonly store = inject(TicketStore);
  private readonly info = inject(SessionStore).info;

  protected readonly algorithms = computed(() => this.info()?.algorithms ?? []);
  protected readonly orderTypes = computed(() => this.info()?.orderTypes ?? []);
  protected readonly sides = computed(() => (this.info()?.sides ?? []).filter((s) => !this.data.closes || s.code === this.data.closes.side));
  protected readonly brokers = this.data.brokers.filter((x) => x !== NOT_RECORDED);
  protected readonly strategies = this.data.strategies.filter((x) => x !== NOT_RECORDED);

  protected readonly form = ticketForm(this.algorithms(), this.data.closes);
  private readonly value = toSignal(this.form.valueChanges.pipe(startWith(null), map(() => this.form.getRawValue())), { requireSync: true });
  /** Only a ticket that opens a position can have a plan and a closing order. */
  protected readonly opens = computed(() => !this.data.closes && this.value().side !== 'SELL');
  protected readonly hasExit = computed(() => this.opens() && this.value().isClosed);
  protected readonly brokerHint = computed(() => this.nameHint(this.value().broker, this.brokers));
  protected readonly strategyHint = computed(() => this.nameHint(this.value().strategy, this.strategies));

  protected readonly messages = computed(() => this.store.check()?.messages ?? []);
  /** After a first try to save, all problems are listed. Before that, only their number, because most fields are still empty. */
  protected readonly wasTried = signal(false);
  protected readonly open = computed(() => (this.store.problems().length === 1 ? '1 entry' : `${this.store.problems().length} entries`));

  constructor() {
    onEscape(this.window, () => this.leave());
    this.form.valueChanges.pipe(startWith(null), debounceTime(PAUSE), takeUntilDestroyed()).subscribe(() => this.store.change(this.draft()));
    effect(() => {
      const problems = this.store.problems();
      untracked(() => markProblems(this.form, problems, this.algorithms()));
    });
    // The closing order starts with the algorithm of the opening one
    this.form.controls.isClosed.valueChanges.pipe(takeUntilDestroyed()).subscribe((isClosed) => {
      const { entry, exit } = this.form.controls;
      if (isClosed && !exit.dirty) exit.patchValue({ execution: entry.value.execution, algorithm: entry.value.algorithm });
    });
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    this.wasTried.set(true);
    this.form.markAllAsTouched();
    const key = await this.store.save(this.draft());
    if (key) this.window.close(key);
  }

  /** The Escape key closes only a ticket without entries. */
  private leave(): void {
    if (!this.form.dirty) this.window.close();
  }

  private draft() {
    return readForm(this.form, !!this.data.closes);
  }

  private nameHint(typed: string, known: readonly string[]): string {
    const other = sameName(typed, known);
    return other ? `The blotter already has this name as ${other}. Write it in the same way if you mean the same one.` : '';
  }
}
