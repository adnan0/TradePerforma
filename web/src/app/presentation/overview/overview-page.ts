import { NgTemplateOutlet } from '@angular/common';
import { Component, computed, inject } from '@angular/core';
import { MatButton } from '@angular/material/button';
import { MatIcon } from '@angular/material/icon';
import { MatProgressBar } from '@angular/material/progress-bar';
import { RouterLink } from '@angular/router';

import { BlotterStore } from '../../application/blotter.store';
import { OverviewStore } from '../../application/overview.store';
import { Address } from '../../application/ports/browser';
import { counted } from '../../domain/figures';
import type { ImportItem, RunSummary } from '../../domain/overview';
import type { TableColumn } from '../../domain/table';
import { GroupBars } from '../charts/group-bars';
import { PnlCurveChart } from '../charts/pnl-curve';
import { DataTable } from '../parts/data-table';
import { ProblemNotice } from '../parts/problem-notice';
import { TaskButton } from '../parts/task-button';
import { Level, Meaning, Money, RichText } from '../parts/trade-parts';
import { PageHead } from '../shell/page-head';
import { NewTrade } from '../ticket/new-trade';
import { AskPanel } from './ask-panel';

const IMPORTS: readonly TableColumn<ImportItem>[] = [
  { name: 'file', label: 'File', value: (r) => r.file },
  { name: 'format', label: 'Format', value: (r) => r.format },
  { name: 'status', label: 'Status', value: (r) => r.status, mark: (r) => (r.isStored ? 'ok' : 'review') },
  { name: 'accepted', label: 'Accepted', value: (r) => r.accepted, isNumber: true },
  { name: 'rejected', label: 'Rejected', value: (r) => r.rejected, isNumber: true },
  { name: 'duplicates', label: 'Duplicates', value: (r) => r.duplicates, isNumber: true },
  { name: 'imported', label: 'Imported', value: (r) => r.imported.full, text: (r) => r.imported.text, isNumber: true },
  { name: 'demo', label: 'Demo data', value: (r) => (r.isDemo ? 'Yes' : 'No'), isExtra: true },
];
const RUNS: readonly TableColumn<RunSummary>[] = [
  { name: 'started', label: 'Started', value: (r) => r.started.full, text: (r) => r.started.text },
  { name: 'type', label: 'Type', value: (r) => r.type },
  { name: 'notices', label: 'Notices', value: (r) => r.notices, isNumber: true },
  { name: 'status', label: 'Status', value: (r) => r.status, isExtra: true },
];

/** The open session at a glance: the result, what to look at, and what was imported. */
@Component({
  selector: 'tp-overview-page',
  imports: [
    AskPanel, DataTable, GroupBars, Level, MatButton, MatIcon, MatProgressBar, Meaning, Money, NgTemplateOutlet, PageHead, PnlCurveChart, ProblemNotice, RichText, RouterLink, TaskButton,
  ],
  providers: [OverviewStore],
  host: { class: 'flex flex-1 flex-col' },
  templateUrl: './overview-page.html',
})
export class OverviewPage {
  protected readonly store = inject(OverviewStore);
  protected readonly ticket = inject(NewTrade);
  private readonly blotter = inject(BlotterStore);
  private readonly address = inject(Address);

  protected readonly imports = IMPORTS;
  protected readonly runs = RUNS;
  protected readonly isDemo = computed(() => this.store.results()?.isDemo ?? this.store.overview()?.imports.some((i) => i.isDemo && i.isStored) ?? false);
  protected readonly most = computed(() => Math.max(1, ...(this.store.results()?.findings.map((f) => f.count) ?? [])));
  protected readonly byHand = computed(() => {
    const n = this.store.overview()?.tickets ?? 0;
    return n ? `${counted(n, 'trade ticket')} entered by hand` : '';
  });
  /** An analysis that is not on the screen already. A comparison with a historical event is on its own page. */
  protected readonly runName = (run: RunSummary) => (run.isAnalysis && run.id !== this.store.results()?.runId ? `Open the analysis of ${run.started.text}` : null);
  protected readonly analyseAll = () => this.blotter.analyseAll();

  /** The trades with this finding, or with any. */
  protected review(finding: string | null): void {
    this.blotter.showFinding(finding);
    this.address.open('/blotter', { trade: null });
  }
}
