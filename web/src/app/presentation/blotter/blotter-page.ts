import { Component, computed, inject, signal } from '@angular/core';
import { MatButton } from '@angular/material/button';
import { MatIcon } from '@angular/material/icon';
import { MatProgressBar } from '@angular/material/progress-bar';
import { MatSnackBar } from '@angular/material/snack-bar';
import { RouterLink } from '@angular/router';

import { BlotterStore } from '../../application/blotter.store';
import { asProblem } from '../../application/problem';
import { counted } from '../../domain/figures';
import { ProblemNotice } from '../parts/problem-notice';
import { PageHead } from '../shell/page-head';
import { NewTrade } from '../ticket/new-trade';
import { BlotterTable } from './blotter-table';
import { BlotterToolbar } from './blotter-toolbar';
import { TradePanel } from './trade-panel';

@Component({
  selector: 'tp-blotter-page',
  imports: [BlotterTable, BlotterToolbar, MatButton, MatIcon, MatProgressBar, PageHead, ProblemNotice, RouterLink, TradePanel],
  host: { class: 'flex flex-1 flex-col' },
  template: `
    <tp-page-head title="Blotter" [isDemo]="store.blotter()?.hasDemo ?? false">
      <button matButton="filled" (click)="ticket.open()"><mat-icon svgIcon="plus" />New trade</button>
    </tp-page-head>

    @if (store.problem(); as problem) {
      <tp-problem class="m-7" [problem]="problem" (tryAgain)="store.reload()" />
    } @else if (store.isLoading()) {
      <mat-progress-bar mode="indeterminate" aria-hidden="true" />
      <p class="px-7 py-5 text-ink-2" role="status">Checking your trades against market prices…</p>
    } @else if (!store.rows().length) {
      <div class="m-auto flex max-w-[420px] flex-col items-center gap-2 p-7 text-center">
        <h2>Add your first trades</h2>
        <p class="text-ink-2">Import a file from your broker, or enter a trade that was already filled. Each one is analysed as soon as it arrives.</p>
        <div class="mt-2.5 flex flex-wrap justify-center gap-2.5">
          <button matButton="filled" (click)="ticket.open()"><mat-icon svgIcon="plus" />New trade</button>
          <a matButton="outlined" routerLink="/import" queryParamsHandling="preserve"><mat-icon svgIcon="import" />Import trades</a>
        </div>
      </div>
    } @else {
      <tp-blotter-toolbar [isNarrow]="!!store.openKey()" />
      @if (store.blotter()?.problem; as problem) {
        <tp-problem class="mx-7 my-3" [problem]="problem" (tryAgain)="store.reload()" />
      }
      @if (store.selected().length) {
        <div class="flex flex-wrap items-center gap-2.5 border-b border-line bg-plum-soft px-7 py-2 max-sm:px-[18px]" role="status">
          <span class="num font-semibold">{{ selected() }} selected</span>
          <button matButton="filled" class="small-button" [disabled]="!store.canAnalyse() || isAnalysing()" (click)="analyse()">Analyse {{ selected() }}</button>
          <button matButton class="small-button" (click)="store.clearTicks()">Clear</button>
          @if (!store.canAnalyse()) {
            <span class="text-small text-ink-2">Tick at least one closed trade, because open trades have no result yet.</span>
          }
        </div>
      }
      <div class="flex flex-1 items-stretch max-lg:flex-col-reverse">
        <tp-blotter-table class="min-w-0 flex-1" [isNarrow]="!!store.openKey()" />
        @if (store.openKey()) {
          <tp-trade-panel class="w-[496px] shrink-0 border-l border-line max-lg:w-full max-lg:border-b max-lg:border-l-0" (closePosition)="ticket.open($event)" />
        }
      </div>
    }
  `,
})
export class BlotterPage {
  protected readonly store = inject(BlotterStore);
  protected readonly ticket = inject(NewTrade);
  private readonly messages = inject(MatSnackBar);
  protected readonly selected = computed(() => counted(this.store.selected().length));
  protected readonly isAnalysing = signal(false);

  protected async analyse(): Promise<void> {
    this.isAnalysing.set(true);
    try {
      await this.store.analyse();
    } catch (error) {
      this.messages.open(asProblem(error).message, 'Close');
    } finally {
      this.isAnalysing.set(false);
    }
  }
}
