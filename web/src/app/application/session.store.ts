import { computed, effect, inject, Injectable, resource } from '@angular/core';

import { chooseSession } from '../domain/session';
import { Address, Memory } from './ports/browser';
import { SessionGateway } from './ports/gateways';
import { asProblem } from './problem';

const LAST = 'last-session';

/** The app itself, its sessions, and which session and analysis are open. */
@Injectable({ providedIn: 'root' })
export class SessionStore {
  private readonly gateway = inject(SessionGateway);
  private readonly address = inject(Address);
  private readonly memory = inject(Memory);

  private readonly infoData = resource({ loader: ({ abortSignal }) => this.gateway.appInfo(abortSignal) });
  private readonly list = resource({ loader: ({ abortSignal }) => this.gateway.list(abortSignal) });

  readonly info = computed(() => (this.infoData.hasValue() ? this.infoData.value() : null));
  readonly sessions = computed(() => (this.list.hasValue() ? this.list.value() : []));
  readonly isLoading = computed(() => (this.list.isLoading() && !this.list.hasValue()) || (this.infoData.isLoading() && !this.infoData.hasValue()));
  /** Nothing can be shown, for example because the database does not answer. */
  readonly problem = computed(() => {
    const error = this.infoData.error() ?? this.list.error();
    return error ? asProblem(error) : null;
  });
  readonly current = computed(() => chooseSession(this.sessions(), this.address.place().session, this.memory.read(LAST)));
  readonly currentId = computed(() => this.current()?.id ?? null);

  private readonly runData = resource({
    params: () => this.currentId() ?? undefined,
    loader: ({ params, abortSignal }) => this.gateway.runs(params, abortSignal),
  });
  readonly runs = computed(() => (this.runData.hasValue() ? this.runData.value() : []));
  readonly isLoadingRuns = this.runData.isLoading;
  /** The chosen analysis, otherwise the newest. */
  readonly run = computed(() => this.runs().find((x) => x.id === this.address.place().run) ?? this.runs()[0] ?? null);

  constructor() {
    // The address always names the open session, so that it can be reloaded, kept, and opened in a second window
    effect(() => {
      const id = this.currentId();
      if (!id) return;
      this.memory.write(LAST, id);
      if (this.address.place().session !== id) this.address.change({ session: id, run: null, trade: null }, { replace: true });
    });
  }

  choose(sessionId: string): void {
    this.address.change({ session: sessionId, run: null, trade: null });
  }

  chooseRun(runId: string): void {
    this.address.change({ run: runId });
  }

  /** Opens the new session, on this page or on another one. */
  async create(name: string, isPractice: boolean, page?: string): Promise<void> {
    const made = await this.gateway.create(name, isPractice);
    this.list.update((all) => [made, ...(all ?? [])]);
    if (page) this.address.open(page, { session: made.id, run: null, trade: null });
    else this.choose(made.id);
  }

  /** Removes a session with its trades and results. Another one is opened. */
  async delete(sessionId: string): Promise<void> {
    await this.gateway.delete(sessionId);
    this.list.update((all) => (all ?? []).filter((x) => x.id !== sessionId));
  }

  reloadRuns(): void {
    this.runData.reload();
  }

  tryAgain(): void {
    this.infoData.reload();
    this.list.reload();
  }
}
