import { Component, inject } from '@angular/core';
import { MatIconButton } from '@angular/material/button';
import { MatIcon } from '@angular/material/icon';
import { RouterLink } from '@angular/router';

import { Address } from '../../application/ports/browser';

/** Questions to start with. They only open the assistant: nothing is sent before the user says so there, because an answer costs money. */
@Component({
  selector: 'tp-ask-panel',
  imports: [MatIcon, MatIconButton, RouterLink],
  host: { class: 'flex flex-col bg-deep text-deep-ink' },
  template: `
    <div class="flex items-center gap-2.5"><mat-icon svgIcon="assistant" class="size-5! shrink-0" /><h2>Ask about your trades</h2></div>
    <p class="mt-1.5 mb-3.5 text-deep-ink-2">Every figure in an answer is checked against your results before you see it.</p>
    @for (question of questions; track question) {
      <a
        routerLink="/assistant"
        [queryParams]="{ question }"
        queryParamsHandling="merge"
        class="flex min-h-[46px] items-center justify-between gap-3 border-t border-deep-line py-2 text-deep-ink no-underline outline-deep-ink! hover:underline"
      >
        {{ question }}<mat-icon svgIcon="right" class="size-[17px]! shrink-0" />
      </a>
    }
    <span class="flex-1"></span>
    <form class="mt-2 flex h-[46px] shrink-0 items-center gap-2.5 rounded-[11px] border border-deep-line bg-deep-raised pr-1.5 pl-3.5 focus-within:border-deep-ink" (submit)="ask($event, field)">
      <input
        #field
        class="min-w-0 flex-1 bg-transparent text-deep-ink outline-none placeholder:text-deep-ink-2"
        aria-label="Type a question"
        placeholder="Type a question"
        maxlength="1000"
        autocomplete="off"
      />
      <button matIconButton type="submit" class="deep-button" aria-label="Open the assistant with this question"><mat-icon svgIcon="right" /></button>
    </form>
  `,
})
export class AskPanel {
  private readonly address = inject(Address);
  protected readonly questions = [
    'How did I perform in peak hours compared with off-peak hours?',
    'Which strategy had the best and the worst results?',
    'What does a $10,000 order in NVDA usually cost?',
  ];

  protected ask(event: Event, field: HTMLInputElement): void {
    event.preventDefault();
    const text = field.value.trim();
    if (text) this.address.open('/assistant', { trade: null }, { question: text });
    else field.focus();
  }
}
