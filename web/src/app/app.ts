import { DOCUMENT } from '@angular/common';
import { Component, effect, inject } from '@angular/core';

import { LookStore } from './application/look.store';
import { Shell } from './presentation/shell/shell';

@Component({ selector: 'tp-root', imports: [Shell], template: '<tp-shell />' })
export class App {
  constructor() {
    const [page, look] = [inject(DOCUMENT).documentElement, inject(LookStore)];
    effect(() => {
      const chosen = look.chosen();
      if (chosen) page.dataset['theme'] = chosen;
      else delete page.dataset['theme'];
    });
  }
}
