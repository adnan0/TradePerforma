import { computed, inject, Injectable, resource } from '@angular/core';

import { lastValue } from './last-value';
import { Address } from './ports/browser';
import { OverviewGateway } from './ports/gateways';
import { asProblem } from './problem';
import { SessionStore } from './session.store';

/** The open session at a glance. The page provides it, so that it is new each time when the page opens: trades may have arrived since. */
@Injectable()
export class OverviewStore {
  private readonly gateway = inject(OverviewGateway);
  private readonly session = inject(SessionStore);
  private readonly address = inject(Address);

  /** Only a change of these two asks for other results, not every change of the address. */
  private readonly run = computed(() => this.address.place().run);
  private readonly data = resource({
    params: () => {
      const session = this.session.currentId();
      return session ? { session, run: this.run() } : undefined;
    },
    loader: ({ params, abortSignal }) => this.gateway.overview(params.session, params.run, abortSignal),
  });
  readonly overview = lastValue(this.data, this.session.currentId);
  readonly isLoading = this.data.isLoading;
  readonly problem = computed(() => (this.data.error() ? asProblem(this.data.error()) : null));
  readonly results = computed(() => this.overview()?.results ?? null);

  /** Another stored analysis of this session */
  open(runId: string): void {
    this.address.change({ run: runId });
  }

  reload(): void {
    this.data.reload();
  }
}
