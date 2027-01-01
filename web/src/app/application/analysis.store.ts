import { computed, inject, Injectable, resource, signal } from '@angular/core';

import type { AnalysisSelection } from '../domain/performance';
import { lastValue } from './last-value';
import { Address } from './ports/browser';
import { PerformanceGateway } from './ports/gateways';
import { asProblem, type Problem } from './problem';
import { SessionStore } from './session.store';

/** A new analysis: what it can be limited to, how many trades match, and its start. The window provides it, so that each one starts anew. */
@Injectable()
export class AnalysisStore {
  private readonly gateway = inject(PerformanceGateway);
  private readonly session = inject(SessionStore);
  private readonly address = inject(Address);

  private readonly choiceData = resource({
    params: () => this.session.currentId() ?? undefined,
    loader: ({ params, abortSignal }) => this.gateway.choices(params, abortSignal),
  });
  readonly choices = computed(() => (this.choiceData.hasValue() ? this.choiceData.value() : null));

  /** Amounts change nothing about which trades match, so they ask for no new count. */
  private readonly selection = signal<AnalysisSelection | null>(null, { equal: (a, b) => JSON.stringify(a) === JSON.stringify(b) });
  private readonly matchData = resource({
    params: () => {
      const [session, selection] = [this.session.currentId(), this.selection()];
      return session && selection ? { session, selection } : undefined;
    },
    loader: ({ params, abortSignal }) => this.gateway.check(params.session, params.selection, abortSignal),
  });
  readonly match = lastValue(this.matchData, this.session.currentId);
  readonly isCounting = this.matchData.isLoading;

  readonly isRunning = signal(false);
  private readonly startProblem = signal<Problem | null>(null);
  readonly problem = computed(() => {
    const error = this.choiceData.error() ?? this.matchData.error();
    return this.startProblem() ?? (error ? asProblem(error) : null);
  });

  change(selection: AnalysisSelection): void {
    this.selection.set({ ...selection, startingEquity: null, lossLimit: null });
    this.startProblem.set(null);
  }

  /** Stores the analysis and shows it. False: it did not work, and `problem` says why. */
  async start(selection: AnalysisSelection): Promise<boolean> {
    const session = this.session.currentId();
    if (!session || this.isRunning()) return false;
    this.isRunning.set(true);
    this.startProblem.set(null);
    try {
      const run = await this.gateway.start(session, selection);
      this.session.reloadRuns();
      this.address.open('/performance', { run, trade: null });
      return true;
    } catch (error) {
      this.startProblem.set(asProblem(error));
      return false;
    } finally {
      this.isRunning.set(false);
    }
  }
}
