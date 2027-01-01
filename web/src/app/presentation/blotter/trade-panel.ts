import { Component, computed, effect, ElementRef, inject, output, signal, untracked, viewChild } from '@angular/core';
import { MatButton, MatIconButton } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatIcon } from '@angular/material/icon';
import { MatProgressBar } from '@angular/material/progress-bar';
import { MatOption, MatSelect } from '@angular/material/select';
import { MatFormField } from '@angular/material/form-field';
import { MatTab, MatTabGroup, MatTabLabel } from '@angular/material/tabs';

import { BlotterStore } from '../../application/blotter.store';
import type { ClosingTicket } from '../../domain/trade';
import { PriceChart } from '../charts/price-chart';
import { ScoreStrip } from '../charts/score-strip';
import { SlippageRange } from '../charts/slippage-range';
import { ProblemNotice } from '../parts/problem-notice';
import { FigureLine, Level, Money, RichText } from '../parts/trade-parts';
import { RecordFields } from '../parts/record-fields';
import { ConfirmDialog, type Question } from '../shell/dialogs';

/** One trade beside the table: its analysis, its fills, and the original data. */
@Component({
  selector: 'tp-trade-panel',
  imports: [
    FigureLine, Level, MatButton, MatFormField, MatIcon, MatIconButton, MatOption, MatProgressBar, MatSelect, MatTab, MatTabGroup, MatTabLabel, Money, PriceChart, ProblemNotice,
    RecordFields, RichText, ScoreStrip, SlippageRange,
  ],
  templateUrl: './trade-panel.html',
  host: { class: 'block', role: 'region', 'aria-label': 'Analysis of the trade', '(keydown.escape)': 'leave()' },
})
export class TradePanel {
  readonly closePosition = output<ClosingTicket>();
  protected readonly store = inject(BlotterStore);
  private readonly dialog = inject(MatDialog);
  private readonly title = viewChild<ElementRef<HTMLElement>>('title');
  private readonly choice = viewChild(MatSelect);
  protected readonly record = signal(0);
  protected readonly chosenRecord = computed(() => this.store.records()?.[this.record()] ?? null);

  constructor() {
    // Another trade starts at its first record, and a screen reader goes on at its name
    effect(() => {
      const [trade, title] = [this.store.trade(), this.title()];
      untracked(() => this.record.set(0));
      if (trade) title?.nativeElement.focus({ preventScroll: true });
    });
  }

  /** An open list takes the Escape key first. */
  protected leave(): void {
    if (!this.choice()?.panelOpen) this.store.close();
  }

  protected deleteTicket(ticketId: string): void {
    const data: Question = {
      title: 'Delete this ticket?',
      text: 'This removes the ticket with its fills and FIX messages. It cannot be undone. Earlier analyses keep their figures.',
      yes: 'Delete ticket',
      run: () => this.store.deleteTicket(ticketId),
    };
    this.dialog.open(ConfirmDialog, { width: '480px', data });
  }
}
