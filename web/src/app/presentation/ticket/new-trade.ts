import { inject, Injectable } from '@angular/core';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';

import { BlotterStore } from '../../application/blotter.store';
import type { ClosingTicket } from '../../domain/trade';
import { TicketDialog, type TicketWindow } from './ticket-dialog';

/** Opens the window for a new trade, from every page. Once it is saved, the blotter shows the trade with its analysis. */
@Injectable({ providedIn: 'root' })
export class NewTrade {
  private readonly store = inject(BlotterStore);
  private readonly dialog = inject(MatDialog);
  private readonly messages = inject(MatSnackBar);

  /** A click beside the window does not close it, because everything that was typed would be lost. */
  open(closes: ClosingTicket | null = null): void {
    const data: TicketWindow = { closes, brokers: this.store.options().broker, strategies: this.store.options().strategy };
    this.dialog
      .open<TicketDialog, TicketWindow, string>(TicketDialog, { data, disableClose: true, width: '1160px', autoFocus: 'input', ariaModal: true })
      .afterClosed()
      .subscribe((key) => {
        if (!key) return;
        this.store.showSaved(key);
        this.messages.open(closes ? 'The closing order is saved and analysed.' : 'The trade is saved and analysed.', 'Close', { duration: 6_000 });
      });
  }
}
