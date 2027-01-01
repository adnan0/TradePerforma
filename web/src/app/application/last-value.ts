import { linkedSignal, type Resource, type Signal } from '@angular/core';

/** The last answer stays until the next one is there, so that a page does not flicker. For something else (another session, another file) it starts without one. */
export function lastValue<T>(data: Resource<T | undefined>, about: () => unknown): Signal<T | null> {
  return linkedSignal<{ about: unknown; value: T | null }, T | null>({
    source: () => ({ about: about(), value: data.hasValue() ? (data.value() ?? null) : null }),
    computation: (now, before) => now.value ?? (before && Object.is(before.source.about, now.about) ? before.value : null),
  }).asReadonly();
}
