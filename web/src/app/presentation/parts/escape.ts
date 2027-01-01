import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import type { MatDialogRef } from '@angular/material/dialog';
import { filter } from 'rxjs';

/** The Escape key in a window. An open list or calendar above the window takes the key first. Call it in a constructor. */
export function onEscape(window: MatDialogRef<unknown, unknown>, act: () => void): void {
  window.keydownEvents().pipe(filter((e) => e.key === 'Escape'), takeUntilDestroyed()).subscribe(act);
}
