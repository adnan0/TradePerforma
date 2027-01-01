import { Component, computed, inject, signal } from '@angular/core';
import { MatButton } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatIcon } from '@angular/material/icon';
import { MatProgressBar } from '@angular/material/progress-bar';
import { MatTab, MatTabContent, MatTabGroup, MatTabLabel } from '@angular/material/tabs';
import { RouterLink } from '@angular/router';

import { BlotterStore } from '../../application/blotter.store';
import { PerformanceStore } from '../../application/performance.store';
import { counted } from '../../domain/figures';
import type { Tab } from '../../domain/performance';
import { PnlCurveChart } from '../charts/pnl-curve';
import { ScoreStrip } from '../charts/score-strip';
import { SlippageRange } from '../charts/slippage-range';
import { ProblemNotice } from '../parts/problem-notice';
import { FigureLine, Meaning, RichText } from '../parts/trade-parts';
import { PageHead } from '../shell/page-head';
import { NewTrade } from '../ticket/new-trade';
import { AnalysisDialog } from './analysis-dialog';
import { BreakdownTab } from './breakdown-tab';
import { DataTab } from './data-tab';
import { FindingsTab } from './findings-tab';
import { TradesTab } from './trades-tab';

const TABS: Record<Tab, string> = { curve: 'P&L curve', breakdown: 'Breakdown', findings: 'Findings', trades: 'Trades', data: 'Data and method' };

/** One stored analysis: its results, how well the trades were executed, and everything behind it on five tabs. */
@Component({
  selector: 'tp-performance-page',
  imports: [
    BreakdownTab, DataTab, FigureLine, FindingsTab, MatButton, MatIcon, MatProgressBar, MatTab, MatTabContent, MatTabGroup, MatTabLabel, Meaning, PageHead, PnlCurveChart, ProblemNotice,
    RichText, RouterLink, ScoreStrip, SlippageRange, TradesTab,
  ],
  providers: [PerformanceStore],
  host: { class: 'flex flex-1 flex-col' },
  templateUrl: './performance-page.html',
})
export class PerformancePage {
  protected readonly store = inject(PerformanceStore);
  protected readonly blotter = inject(BlotterStore);
  protected readonly ticket = inject(NewTrade);
  private readonly dialog = inject(MatDialog);

  protected readonly names = TABS;
  protected readonly counts = computed<Partial<Record<Tab, number>>>(() => {
    const p = this.store.performance();
    return p ? { findings: p.findings.length, trades: p.trades.length } : {};
  });
  protected readonly index = computed(() => Math.max(0, this.store.tabs().findIndex((t) => t === this.store.tab())));
  protected readonly openTrades = computed(() => counted(this.store.performance()?.trades.length ?? 0));
  /** The day below the mouse is shown in both charts. */
  protected readonly pointer = signal<number | null>(null);
  protected readonly cumulative = computed(() => (this.store.performance()?.pnlLabel.startsWith('Net') ? 'Cumulative net P&L' : 'Cumulative gross P&L'));

  /** A click beside the window does not close it, because the choices would be lost. */
  protected newAnalysis(): void {
    this.dialog.open(AnalysisDialog, { disableClose: true, width: '760px', autoFocus: 'dialog', ariaModal: true });
  }
}
