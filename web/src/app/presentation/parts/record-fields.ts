import { Component, computed, input, signal } from '@angular/core';
import { MatButton } from '@angular/material/button';

import type { SourceRecord } from '../../domain/trade';

/** The tags of a FIX message, or the columns of a file row. The technical tags are shown only when somebody asks for them. */
@Component({
  selector: 'tp-record-fields',
  imports: [MatButton],
  host: { class: 'block' },
  template: `
    <div class="border-t border-line" role="table" [attr.aria-label]="record().title">
      @for (f of shown(); track $index) {
        <div class="num grid items-baseline gap-x-2 border-b border-line px-6 py-[7px]" [class]="hasTags() ? 'grid-cols-[44px_minmax(0,174px)_minmax(0,1fr)]' : 'grid-cols-[minmax(0,11fr)_minmax(0,18fr)]'" role="row">
          @if (hasTags()) {
            <span class="text-small text-ink-3" role="cell">{{ f.tag }}</span>
          }
          <span class="break-words" role="rowheader">{{ f.name }}</span>
          <span class="[overflow-wrap:anywhere]" role="cell">{{ f.value }} <span class="text-ink-3">{{ f.meaning }}</span></span>
        </div>
      }
    </div>
    @if (technical()) {
      <div class="flex flex-wrap items-center justify-between gap-2 px-6 py-2.5 text-small text-ink-3">
        <span>{{ showsAll() ? 'All fields of the message.' : shown().length + ' of ' + record().fields.length + ' fields. The others are technical, for example message numbers.' }}</span>
        <button matButton class="small-button" type="button" (click)="showsAll.set(!showsAll())">{{ showsAll() ? 'Show less' : 'Show all' }}</button>
      </div>
    }
  `,
})
export class RecordFields {
  readonly record = input.required<SourceRecord>();
  protected readonly showsAll = signal(false);
  protected readonly technical = computed(() => this.record().fields.filter((f) => !f.main).length);
  protected readonly shown = computed(() => this.record().fields.filter((f) => f.main || this.showsAll()));
  protected readonly hasTags = computed(() => this.record().fields.some((f) => f.tag));
}
