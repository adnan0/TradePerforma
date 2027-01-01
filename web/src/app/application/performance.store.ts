import { computed, inject, Injectable, resource } from '@angular/core';

import { type Tab, tabsOf } from '../domain/performance';
import { lastValue } from './last-value';
import { Address } from './ports/browser';
import { PerformanceGateway } from './ports/gateways';
import { asProblem } from './problem';
import { SessionStore } from './session.store';

/** One stored analysis and its open tab. The page provides it, so that it is new each time when the page opens: trades may have arrived since. */
@Injectable()
export class PerformanceStore {
  private readonly gateway = inject(PerformanceGateway);
  private readonly session = inject(SessionStore);
  private readonly address = inject(Address);

  /** That of the address. While the list is loading it can be a new one, and after that only one that exists counts. */
  private readonly runId = computed(() => {
    const [wanted, runs] = [this.address.place().run, this.session.runs()];
    return wanted && (this.session.isLoadingRuns() || runs.some((r) => r.id === wanted)) ? wanted : (runs[0]?.id ?? null);
  });
  private readonly data = resource({
    params: () => {
      const [session, run] = [this.session.currentId(), this.runId()];
      return session && run ? { session, run } : undefined;
    },
    loader: ({ params, abortSignal }) => this.gateway.performance(params.session, params.run, abortSignal),
  });
  readonly performance = lastValue(this.data, this.session.currentId);
  readonly isLoading = computed(() => this.data.isLoading() || (this.session.isLoadingRuns() && !this.runId()));
  readonly problem = computed(() => (this.data.error() ? asProblem(this.data.error()) : null));

  readonly tabs = computed(() => {
    const p = this.performance();
    return p ? tabsOf(p) : [];
  });
  readonly tab = computed<Tab | null>(() => this.tabs().find((t) => t === this.address.place().tab) ?? this.tabs()[0] ?? null);
  /** What is chosen on the tab: how to break the results down, or a type of findings */
  readonly view = computed(() => this.address.place().view);

  /** The Back button leaves the page, and does not go through its tabs. */
  showTab(tab: Tab): void {
    if (tab !== this.tab()) this.address.change({ tab, view: null }, { replace: true });
  }

  show(view: string): void {
    this.address.change({ tab: this.tab(), view: view || null }, { replace: true });
  }

  reload(): void {
    this.data.reload();
  }
}
