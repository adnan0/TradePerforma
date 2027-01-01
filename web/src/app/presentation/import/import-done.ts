import { afterNextRender, Component, ElementRef, inject, input, viewChild } from '@angular/core';
import { MatButton } from '@angular/material/button';
import { MatIcon } from '@angular/material/icon';
import { MatProgressBar } from '@angular/material/progress-bar';

import { BlotterStore } from '../../application/blotter.store';
import { ImportResultStore } from '../../application/import.store';
import type { ImportResult, NewFinding } from '../../domain/import';
import type { TableColumn } from '../../domain/table';
import { DataTable } from '../parts/data-table';
import { ProblemNotice } from '../parts/problem-notice';
import { TaskButton } from '../parts/task-button';

const FINDINGS: readonly TableColumn<NewFinding>[] = [
  { name: 'symbol', label: 'Symbol', value: (r) => r.symbol },
  { name: 'opened', label: 'Opened', value: (r) => r.opened.at, text: (r) => r.opened.text },
  { name: 'finding', label: 'Finding', value: (r) => r.name, mark: (r) => r.level },
  { name: 'level', label: 'Level', value: (r) => (r.level === 'review' ? 'To review' : 'Information'), isExtra: true },
  { name: 'text', label: 'Details', value: (r) => r.text, isLong: true },
];

/** After an import: what was stored, and what was found in the new trades. */
@Component({
  selector: 'tp-import-done',
  imports: [DataTable, MatButton, MatIcon, MatProgressBar, ProblemNotice, TaskButton],
  host: { class: 'block' },
  template: `
    <section class="border-b border-line px-7 py-8 max-sm:px-[18px]">
      <h2 #title tabindex="-1" class="flex items-center gap-2.5 text-title outline-none"><mat-icon svgIcon="check" class="shrink-0 text-gain-mark!" />{{ done().file }} is imported</h2>
      <p class="mt-1.5 text-ink-2" role="status">{{ done().text }}</p>
      <div class="mt-5 flex flex-wrap gap-2.5">
        <button matButton="filled" (click)="store.openTrade(null)"><mat-icon svgIcon="blotter" />Open the blotter</button>
        <tp-task-button label="Analyse all trades" busy="Analysing…" icon="performance" look="outlined" [task]="analyseAll" />
        <button matButton (click)="store.clear()">Import another file</button>
      </div>
    </section>
    @if (store.isChecking()) {
      <mat-progress-bar mode="indeterminate" aria-hidden="true" />
      <p class="px-7 py-5 text-ink-2 max-sm:px-[18px]" role="status">Checking the new trades against market prices…</p>
    } @else if (store.problem(); as problem) {
      <tp-problem class="m-7" [problem]="problem" (tryAgain)="store.checkAgain()" />
    } @else if (store.findings(); as found) {
      @if (found.problem; as problem) {
        <tp-problem class="m-7" [problem]="problem" (tryAgain)="store.checkAgain()" />
      }
      @if (found.findings.length) {
        <tp-data-table
          heading="Findings in the new trades"
          fileName="new_findings.csv"
          action="Analysis"
          [note]="found.summary"
          [actionName]="tradeName"
          [rows]="found.findings"
          [columns]="columns"
          (act)="store.openTrade($event.key)"
        />
      } @else if (found.summary) {
        <p class="px-7 pt-5 max-sm:px-[18px]">{{ found.summary }}</p>
      }
      @if (found.missingPrices) {
        <p class="px-7 py-3.5 text-small text-ink-3 max-sm:px-[18px]">{{ found.missingPrices }}</p>
      }
    }
  `,
})
export class ImportDone {
  readonly done = input.required<ImportResult>();
  protected readonly store = inject(ImportResultStore);
  private readonly blotter = inject(BlotterStore);
  private readonly title = viewChild.required<ElementRef<HTMLElement>>('title');
  protected readonly columns = FINDINGS;
  protected readonly tradeName = (r: NewFinding) => `Analysis of ${r.symbol}, ${r.opened.text}`;
  protected readonly analyseAll = () => this.blotter.analyseAll();

  constructor() {
    // The button that was pressed is gone, so the keyboard goes on here
    afterNextRender(() => this.title().nativeElement.focus());
  }
}
