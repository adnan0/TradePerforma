import { computed, inject, Injectable, linkedSignal, resource, signal } from '@angular/core';

import { allProblems, newReference, type SettingsOf, type TicketCheck, type TicketDraft, type TicketEntry, toEntry, unreadable, type Unreadable } from '../domain/ticket';
import { TicketGateway } from './ports/gateways';
import { asProblem, Problem } from './problem';
import { SessionStore } from './session.store';

/** One trade ticket. Each window has its own, so it is provided by the window and not in the root. */
@Injectable()
export class TicketStore {
  private readonly gateway = inject(TicketGateway);
  private readonly session = inject(SessionStore);
  private readonly reference = newReference(crypto.getRandomValues(new Uint8Array(6)));
  /** Equal entries are the same one, so that they are not checked twice. */
  private readonly entry = signal<TicketEntry | undefined>(undefined, { equal: (a, b) => JSON.stringify(a) === JSON.stringify(b) });
  private readonly unread = signal<readonly Unreadable[]>([]);

  private readonly data = resource({ params: () => this.entry(), loader: ({ params, abortSignal }) => this.gateway.check(params, abortSignal) });
  /** The last answer stays until the next one is there, so that the messages do not flicker while a person types. */
  readonly check = linkedSignal<TicketCheck | null, TicketCheck | null>({
    source: () => (this.data.hasValue() ? this.data.value() : null),
    computation: (now, before) => now ?? before?.value ?? null,
  });
  readonly checkProblem = computed(() => (this.data.error() ? asProblem(this.data.error()) : null));
  /** True when the answer belongs to what stands in the form now. */
  private readonly isChecked = computed(() => this.data.hasValue() && !this.data.isLoading());
  /** What has to be corrected before the ticket can be saved */
  readonly problems = computed(() => allProblems(this.unread(), this.check()?.problems ?? []));

  readonly isSaving = signal(false);
  readonly saveProblem = signal<Problem | null>(null);
  /** The blotter has the same fill already. Only the user knows whether this is another one. */
  readonly isRepeat = signal(false);
  readonly isSeparate = signal(false);

  change(draft: TicketDraft): void {
    const before = this.entry();
    this.unread.set(unreadable(draft, this.settingsOf));
    this.entry.set(toEntry(draft, this.reference, this.settingsOf));
    if (this.entry() === before) return;
    this.isRepeat.set(false);
    this.isSeparate.set(false);
    this.saveProblem.set(null);
  }

  /** Saves what stands in the form now, also when the last key was pressed a moment ago. The answer is the key of the trade, or null when it was not
   *  saved. Then `problems`, `saveProblem`, or `isRepeat` says why. */
  async save(draft: TicketDraft): Promise<string | null> {
    this.change(draft);
    const [session, entry] = [this.session.currentId(), this.entry()];
    if (!session || !entry || this.isSaving() || this.unread().length || (this.isChecked() && this.problems().length)) return null;
    this.isSaving.set(true);
    this.saveProblem.set(null);
    try {
      return await this.gateway.save(session, entry, this.isSeparate());
    } catch (error) {
      const problem = asProblem(error);
      if (problem.code === 'REPEAT_IMPORT') this.isRepeat.set(true);
      else this.saveProblem.set(problem);
      return null;
    } finally {
      this.isSaving.set(false);
    }
  }

  private readonly settingsOf: SettingsOf = (code) => this.session.info()?.algorithms.find((a) => a.code === code)?.settings ?? [];
}
