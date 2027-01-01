import { Directive, inject, input, TemplateRef } from '@angular/core';

/** How the cells of one column are drawn, when a text is not enough: `<ng-template tpCell="pnl" [tpCellOf]="rows()" let-row>`. The rows only say what type `row` has. */
@Directive({ selector: 'ng-template[tpCell]' })
export class Cell<T> {
  readonly column = input.required<string>({ alias: 'tpCell' });
  readonly tpCellOf = input.required<readonly T[]>();
  readonly template = inject<TemplateRef<{ readonly $implicit: T }>>(TemplateRef);

  static ngTemplateContextGuard<T>(cell: Cell<T>, context: unknown): context is { readonly $implicit: T } {
    return !!context;
  }
}

/** What stands below one column, for example the scale of its drawings. */
@Directive({ selector: 'ng-template[tpFoot]' })
export class Foot {
  readonly column = input.required<string>({ alias: 'tpFoot' });
  readonly template = inject<TemplateRef<void>>(TemplateRef);
}
