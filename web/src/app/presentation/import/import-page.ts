import { Component, inject } from '@angular/core';
import { MatTab, MatTabContent, MatTabGroup } from '@angular/material/tabs';

import { BlotterStore } from '../../application/blotter.store';
import { FileImportStore, FixImportStore, ImportResultStore } from '../../application/import.store';
import { PageHead } from '../shell/page-head';
import { FileImport } from './file-import';
import { FixImport } from './fix-import';
import { ImportDone } from './import-done';

/** Trades from a file or a FIX log. Nothing is stored before the user has seen every row. A file that was chosen stays when the other tab is opened. */
@Component({
  selector: 'tp-import-page',
  imports: [FileImport, FixImport, ImportDone, MatTab, MatTabContent, MatTabGroup, PageHead],
  providers: [ImportResultStore, FileImportStore, FixImportStore],
  host: { class: 'flex flex-1 flex-col' },
  template: `
    <tp-page-head title="Import" [isDemo]="blotter.blotter()?.hasDemo ?? false" />
    @if (result.done(); as done) {
      <tp-import-done [done]="done" />
    } @else {
      <mat-tab-group class="page-tabs flex-1 [--tab-space:28px] max-sm:[--tab-space:18px]" animationDuration="0ms" mat-stretch-tabs="false" aria-label="Kind of import" [(selectedIndex)]="tab">
        <mat-tab label="CSV or JSON file"><ng-template matTabContent><tp-file-import /></ng-template></mat-tab>
        <mat-tab label="FIX messages"><ng-template matTabContent><tp-fix-import /></ng-template></mat-tab>
      </mat-tab-group>
    }
  `,
})
export class ImportPage {
  protected readonly blotter = inject(BlotterStore);
  protected readonly result = inject(ImportResultStore);
  /** After an import the next file is probably of the same kind. */
  protected tab = 0;
}
