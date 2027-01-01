import { Component, input, output, signal } from '@angular/core';
import { MatButton } from '@angular/material/button';
import { MatIcon } from '@angular/material/icon';

/** Takes one file: with the button, or dropped on the page. Afterwards it shows its name and what is in it. */
@Component({
  selector: 'tp-file-field',
  imports: [MatButton, MatIcon],
  host: { class: 'block' },
  template: `
    <input #field type="file" class="hidden" [accept]="accept()" [attr.aria-label]="label()" (change)="take(field.files); field.value = ''" />
    @if (name(); as name) {
      <div class="flex flex-wrap items-center gap-3.5">
        <span class="flex size-11 shrink-0 items-center justify-center rounded-[10px] bg-plum-soft text-plum"><mat-icon svgIcon="file" class="size-[22px]!" /></span>
        <div class="min-w-0 flex-[1_1_200px]">
          <h2 class="break-words">{{ name }}</h2>
          <p class="text-ink-2" role="status">{{ summary() }}</p>
        </div>
        <button matButton="outlined" type="button" (click)="field.click()">Choose another file</button>
        <ng-content />
      </div>
    } @else {
      <div
        class="flex flex-col items-center gap-2 rounded-[14px] border border-dashed px-6 py-12 text-center"
        [class]="isOver() ? 'border-plum bg-plum-soft' : 'border-line-2 bg-wash'"
        (dragover)="$event.preventDefault(); isOver.set(true)"
        (dragleave)="isOver.set(false)"
        (drop)="drop($event)"
      >
        <span class="flex size-11 items-center justify-center rounded-[10px] bg-plum-soft text-plum"><mat-icon svgIcon="import" class="size-[22px]!" /></span>
        <h2>{{ title() }}</h2>
        <p class="max-w-[460px] text-ink-2">{{ hint() }}</p>
        <button matButton="filled" type="button" class="mt-2.5!" (click)="field.click()">Choose a file</button>
      </div>
    }
    @if (refused(); as reason) {
      <p class="mt-3 text-loss" role="alert">{{ reason }}</p>
    }
  `,
})
export class FileField {
  readonly label = input.required<string>();
  readonly title = input.required<string>();
  readonly hint = input.required<string>();
  /** Endings with their dot, for example `.csv,.json` */
  readonly accept = input.required<string>();
  readonly name = input<string | null>(null);
  readonly summary = input('');
  readonly refused = input<string | null>(null);
  readonly chosen = output<File>();
  protected readonly isOver = signal(false);

  protected take(files: FileList | null | undefined): void {
    const file = files?.[0];
    if (file) this.chosen.emit(file);
  }

  protected drop(event: DragEvent): void {
    event.preventDefault();
    this.isOver.set(false);
    this.take(event.dataTransfer?.files);
  }
}
