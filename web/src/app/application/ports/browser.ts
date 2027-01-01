import type { Signal } from '@angular/core';

/** What the address of the page says, so that a reload or a bookmark shows the same page again. */
export interface Place {
  readonly session: string | null;
  readonly run: string | null;
  readonly trade: string | null;
  /** The chosen tab of this page, and what is chosen on it. Another page starts without them */
  readonly tab: string | null;
  readonly view: string | null;
}

export abstract class Address {
  abstract readonly place: Signal<Place>;
  /** Changes only what is given. `replace` leaves no step for the Back button. */
  abstract change(place: Partial<Place>, options?: { readonly replace?: boolean }): void;
  /** Opens another page, with the same session. */
  abstract open(page: string, place?: Partial<Place>, more?: Readonly<Record<string, string>>): void;
}

/** Keeps small choices on this computer: the look, the columns, and the last session. Never trades. */
export abstract class Memory {
  abstract read(name: string): string | null;
  abstract write(name: string, value: string): void;
}

export abstract class Download {
  abstract save(fileName: string, content: string): void;
}
