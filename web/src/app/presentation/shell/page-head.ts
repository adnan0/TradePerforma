import { Component, ElementRef, inject, input, viewChild } from '@angular/core';
import { MatButton } from '@angular/material/button';
import { MatIcon } from '@angular/material/icon';
import { MatMenu, MatMenuItem, MatMenuTrigger } from '@angular/material/menu';

import { Address } from '../../application/ports/browser';
import { SessionStore } from '../../application/session.store';

/** The top of every page: its name, the chosen analysis, the question field, and the button of the page. */
@Component({
  selector: 'tp-page-head',
  imports: [MatButton, MatIcon, MatMenu, MatMenuItem, MatMenuTrigger],
  host: { class: 'flex flex-wrap items-center gap-x-3 gap-y-2.5 border-b border-line px-7 py-4 max-sm:px-[18px]', '(document:keydown)': 'shortcut($event)' },
  template: `
    <h1>{{ title() }}</h1>
    @if (isDemo()) {
      <span class="inline-flex h-6 items-center rounded-[7px] bg-wine-soft px-2 text-small font-medium text-wine">Demo data, not real results</span>
    }
    <span class="flex-1"></span>
    <ng-content select="[tpFirst]" />
    @if (session.run(); as run) {
      <button matButton="outlined" [matMenuTriggerFor]="runs">
        <span class="font-normal text-ink-3">Analysis</span>&nbsp; {{ run.startedAt.text }}
        <mat-icon svgIcon="down" iconPositionEnd />
      </button>
      <mat-menu #runs="matMenu" xPosition="before">
        @for (r of session.runs(); track r.id) {
          <button mat-menu-item role="menuitemradio" [attr.aria-checked]="r.id === run.id" (click)="session.chooseRun(r.id)">
            <mat-icon [svgIcon]="r.id === run.id ? 'check' : 'performance'" />{{ r.label }}
          </button>
        }
      </mat-menu>
    }
    <form class="flex h-9 min-w-[220px] flex-[0_1_320px] items-center gap-2 rounded-[9px] border border-line-2 bg-wash pr-2 pl-3 focus-within:border-plum" (submit)="ask($event)">
      <mat-icon svgIcon="assistant" class="size-[17px]! shrink-0 text-ink-3" />
      <input
        #question
        class="num min-w-0 flex-1 bg-transparent text-ink outline-none placeholder:text-ink-3"
        aria-label="Ask about your trades"
        placeholder="Ask about your trades"
        maxlength="1000"
        autocomplete="off"
      />
      <kbd class="rounded-[5px] border border-line-2 bg-ground px-1.5 font-sans text-small text-ink-3">Ctrl K</kbd>
    </form>
    <ng-content />
  `,
})
export class PageHead {
  readonly title = input.required<string>();
  readonly isDemo = input(false);
  protected readonly session = inject(SessionStore);
  private readonly address = inject(Address);
  private readonly question = viewChild.required<ElementRef<HTMLInputElement>>('question');

  protected shortcut(event: KeyboardEvent): void {
    if (event.key.toLowerCase() !== 'k' || !(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey) return;
    event.preventDefault();
    this.question().nativeElement.focus();
  }

  /** Only opens the assistant with the question. Nothing is sent before the user says so there, because an answer costs money. */
  protected ask(event: Event): void {
    event.preventDefault();
    const text = this.question().nativeElement.value.trim();
    if (text) this.address.open('/assistant', { trade: null }, { question: text });
  }
}
