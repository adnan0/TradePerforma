import { DOCUMENT } from '@angular/common';
import { computed, inject, Injectable } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { Router } from '@angular/router';
import { map } from 'rxjs';

import { Address, Download, Memory, type Place } from '../../application/ports/browser';

/** The session, the analysis, the open trade, and the tab stand behind the question mark of the address. */
@Injectable()
export class RouterAddress extends Address {
  private readonly router = inject(Router);
  private readonly url = toSignal(this.router.events.pipe(map(() => this.router.url)), { initialValue: this.router.url });

  override readonly place = computed<Place>(
    () => {
      const query = this.router.parseUrl(this.url()).queryParamMap;
      return { session: query.get('session'), run: query.get('run'), trade: query.get('trade'), tab: query.get('tab'), view: query.get('view') };
    },
    { equal: (a, b) => a.session === b.session && a.run === b.run && a.trade === b.trade && a.tab === b.tab && a.view === b.view },
  );

  override change(place: Partial<Place>, options?: { readonly replace?: boolean }): void {
    // While another page is being opened, the change belongs to that page. Else it would bring the old page back
    const going = this.router.currentNavigation()?.extractedUrl;
    if (!going) {
      void this.router.navigate([], { queryParams: place, queryParamsHandling: 'merge', replaceUrl: options?.replace ?? false });
      return;
    }
    const next = this.router.parseUrl(this.router.serializeUrl(going));
    next.queryParams = Object.fromEntries(Object.entries({ ...next.queryParams, ...place }).filter(([, value]) => value !== null && value !== undefined));
    if (next.toString() !== going.toString()) void this.router.navigateByUrl(next, { replaceUrl: options?.replace ?? false });
  }

  override open(page: string, place: Partial<Place> = {}, more: Readonly<Record<string, string>> = {}): void {
    void this.router.navigate([page], { queryParams: { tab: null, view: null, ...place, ...more }, queryParamsHandling: 'merge' });
  }
}

/** The browser can refuse to keep anything, for example in a private window. Then the choice counts until the page is closed. */
@Injectable()
export class LocalMemory extends Memory {
  private readonly window = inject(DOCUMENT).defaultView;
  private readonly here = new Map<string, string>();

  override read(name: string): string | null {
    try {
      return this.window?.localStorage.getItem(`trade-performer.${name}`) ?? this.here.get(name) ?? null;
    } catch {
      return this.here.get(name) ?? null;
    }
  }

  override write(name: string, value: string): void {
    this.here.set(name, value);
    try {
      this.window?.localStorage.setItem(`trade-performer.${name}`, value);
    } catch {
      // Kept in `here`
    }
  }
}

@Injectable()
export class BrowserDownload extends Download {
  private readonly document = inject(DOCUMENT);

  override save(fileName: string, content: string): void {
    // The mark in front tells Excel that the file is UTF-8
    const url = URL.createObjectURL(new Blob(['\uFEFF', content], { type: 'text/csv;charset=utf-8' }));
    const link = this.document.createElement('a');
    link.href = url;
    link.download = fileName;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1_000);
  }
}
