import { inject, Injectable, signal } from '@angular/core';

import { Memory } from './ports/browser';

export type Look = 'light' | 'dark';

/** Light or dark. Until the user chooses, it is as the computer is set. */
@Injectable({ providedIn: 'root' })
export class LookStore {
  private readonly memory = inject(Memory);
  readonly chosen = signal<Look | null>(this.remembered());

  choose(look: Look): void {
    this.chosen.set(look);
    this.memory.write('look', look);
  }

  private remembered(): Look | null {
    const look = this.memory.read('look');
    return look === 'light' || look === 'dark' ? look : null;
  }
}
