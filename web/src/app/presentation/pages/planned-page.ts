import { Component, computed, inject } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { MatButton } from '@angular/material/button';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { map } from 'rxjs';

import { SessionStore } from '../../application/session.store';
import { PageHead } from '../shell/page-head';

/** Stands in for the pages that follow in the next steps of the plan. */
@Component({
  selector: 'tp-planned-page',
  imports: [MatButton, PageHead, RouterLink],
  template: `
    <tp-page-head [title]="title()" />
    <div class="mx-auto flex max-w-[460px] flex-col items-center gap-3 px-7 py-24 text-center">
      <h2>{{ title() }} is not in the new website yet</h2>
      @if (question(); as q) {
        <p class="text-ink-2">Your question was: “{{ q }}”. Nothing was sent and nothing was charged.</p>
      }
      @if (run() && title() === 'Performance') {
        <p class="text-ink-2">The analysis of {{ run()!.label }} is stored.</p>
      }
      <p class="text-ink-2">Until it is there, use this page in the current app. Both show the same sessions and trades.</p>
      <a matButton="outlined" routerLink="/blotter" queryParamsHandling="preserve">Go to Blotter</a>
    </div>
  `,
})
export class PlannedPage {
  private readonly route = inject(ActivatedRoute);
  protected readonly run = inject(SessionStore).run;
  protected readonly title = toSignal(this.route.title.pipe(map((x) => x ?? '')), { initialValue: '' });
  private readonly query = toSignal(this.route.queryParamMap);
  protected readonly question = computed(() => this.query()?.get('question') ?? null);
}
