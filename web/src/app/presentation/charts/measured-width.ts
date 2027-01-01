import { afterNextRender, DestroyRef, ElementRef, inject, type Signal, signal } from '@angular/core';

/** The width of the component in pixels. A chart is drawn as wide as its place, so that its text always keeps its size. */
export function measuredWidth(start: number, least = 240): Signal<number> {
  const [place, destroyed, width] = [inject<ElementRef<HTMLElement>>(ElementRef).nativeElement, inject(DestroyRef), signal(start)];
  afterNextRender(() => {
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(([entry]) => entry && width.set(Math.max(least, Math.round(entry.contentRect.width))));
    observer.observe(place);
    destroyed.onDestroy(() => observer.disconnect());
  });
  return width.asReadonly();
}
