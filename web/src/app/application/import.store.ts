import { computed, inject, Injectable, linkedSignal, resource, type Signal, signal, type WritableSignal } from '@angular/core';

import {
  canImport, type FileCheck, fileProblem, type FileRules, type FixCheck, type ImportChoices, type ImportCounts, importedText, type ImportResult, isDemoFile, missingFields, needsTimeZone,
  type RejectedRow, type RowKind, suggestedColumns,
} from '../domain/import';
import { tableCsv, type TableColumn } from '../domain/table';
import { BlotterStore } from './blotter.store';
import { lastValue } from './last-value';
import { Address, Download } from './ports/browser';
import { ImportGateway } from './ports/gateways';
import { asProblem, Problem } from './problem';
import { SessionStore } from './session.store';

/** What came of the last import of the open page: its findings, and where to go from there. */
@Injectable()
export class ImportResultStore {
  private readonly gateway = inject(ImportGateway);
  private readonly blotter = inject(BlotterStore);
  private readonly session = inject(SessionStore);
  private readonly address = inject(Address);

  /** Another session has nothing to do with it. */
  private readonly stored = linkedSignal<string | null, ImportResult | null>({ source: this.session.currentId, computation: () => null });
  readonly done = this.stored.asReadonly();
  private readonly data = resource({
    params: () => {
      const [session, done] = [this.session.currentId(), this.done()];
      return session && done ? { session, id: done.id } : undefined;
    },
    loader: ({ params, abortSignal }) => this.gateway.findings(params.session, params.id, abortSignal),
  });
  readonly findings = computed(() => (this.data.hasValue() ? this.data.value() : null));
  readonly isChecking = this.data.isLoading;
  readonly problem = computed(() => (this.data.error() ? asProblem(this.data.error()) : null));

  show(done: ImportResult): void {
    this.stored.set(done);
    this.blotter.reload();
  }

  /** Back to the form, for the next file. */
  clear(): void {
    this.stored.set(null);
  }

  checkAgain(): void {
    this.data.reload();
  }

  openTrade(key: string | null): void {
    this.blotter.clearFilters();
    this.address.open('/blotter', { trade: key });
  }
}

/** What both kinds of import have in common: the file, its last questions, and saving it once. */
abstract class AnyImport<Check extends { readonly isRepeat: boolean }> {
  protected readonly gateway = inject(ImportGateway);
  protected readonly session = inject(SessionStore);
  private readonly result = inject(ImportResultStore);

  private readonly chosen = signal<File | null>(null);
  readonly file = this.chosen.asReadonly();
  /** Why a file was not taken at all */
  readonly refused = signal<string | null>(null);

  abstract readonly check: Signal<Check | null>;
  /** The check belongs to what stands on the page now. */
  protected abstract readonly isChecked: Signal<boolean>;
  protected abstract readonly canSave: Signal<boolean>;
  protected abstract send(session: string, file: File): Promise<ImportResult>;
  protected abstract checkAgain(): void;

  readonly isDemo = linkedSignal(() => isDemoFile(this.file()?.name ?? ''));
  readonly confirmRepeat: WritableSignal<boolean> = linkedSignal({ source: this.file, computation: () => false });
  readonly isSaving = signal(false);
  readonly saveProblem: WritableSignal<Problem | null> = linkedSignal({ source: this.file, computation: () => null });
  readonly canImport = computed(() => this.isChecked() && !this.isSaving() && this.canSave());

  choose(file: File): void {
    const problem = fileProblem(file, this.session.info()?.uploadMaxMb ?? 25);
    this.refused.set(problem);
    if (!problem) this.chosen.set(file);
  }

  /** Without a file, as in the beginning */
  clear(): void {
    this.chosen.set(null);
    this.refused.set(null);
  }

  async save(): Promise<void> {
    const [session, file] = [this.session.currentId(), this.file()];
    if (!session || !file || !this.canImport()) return;
    this.isSaving.set(true);
    this.saveProblem.set(null);
    try {
      const done = await this.send(session, file);
      this.chosen.set(null);
      // While it was saved, another session can have been opened
      if (this.session.currentId() === session) this.result.show(done);
    } catch (error) {
      const problem = asProblem(error);
      this.saveProblem.set(problem);
      // Imported in another window since the check: then the next check asks about it
      if (problem.code === 'REPEAT_IMPORT') this.checkAgain();
    } finally {
      this.isSaving.set(false);
    }
  }
}

export const REJECTED_COLUMNS: readonly TableColumn<RejectedRow>[] = [
  { name: 'row', label: 'Row', value: (r) => r.row, isNumber: true },
  { name: 'field', label: 'Field', value: (r) => r.title.split(':')[0]! },
  { name: 'value', label: 'Value', value: (r) => r.value },
  { name: 'reason', label: 'Reason', value: (r) => r.text, isLong: true },
  { name: 'code', label: 'Code', value: (r) => r.code, isExtra: true },
];
export const REJECTED_FILE = 'rejected_rows.csv';

/** A CSV or JSON file with trades. */
@Injectable()
export class FileImportStore extends AnyImport<FileCheck> {
  private readonly download = inject(Download);

  // ---- what is in the file
  private readonly kind: WritableSignal<RowKind | null> = linkedSignal({ source: this.file, computation: () => null });
  private readonly contentData = resource({
    params: () => {
      const file = this.file();
      return file ? { file, kind: this.kind() } : undefined;
    },
    loader: ({ params, abortSignal }) => this.gateway.read(this.session.currentId()!, params.file, params.kind, abortSignal),
  });
  readonly content = lastValue(this.contentData, this.file);
  readonly profile = computed(() => this.kind() ?? this.content()?.profile ?? 'EXECUTION');

  // ---- how it is read
  readonly columns: WritableSignal<Readonly<Record<string, string>>> = linkedSignal(() => suggestedColumns(this.content()?.fields ?? []));
  readonly missing = computed(() => missingFields(this.content()?.fields ?? [], this.columns()));
  /** The choice stays when only the kind of row changes. */
  private readonly zoneOfFile = computed(() => ({ file: this.file(), zone: this.content()?.timeZone ?? null }), { equal: (a, b) => a.file === b.file && a.zone === b.zone });
  readonly timeZone: WritableSignal<string | null> = linkedSignal({ source: this.zoneOfFile, computation: (x) => x.zone });
  readonly dateFormat: WritableSignal<string> = linkedSignal({ source: this.file, computation: () => '' });
  readonly sellMayOpenShort: WritableSignal<boolean> = linkedSignal({ source: this.file, computation: () => false });
  private readonly rules = computed<FileRules | undefined>(
    () =>
      this.contentData.hasValue() && !this.missing().length
        ? { profile: this.profile(), mapping: this.columns(), timeZone: this.timeZone(), dateFormat: this.dateFormat().trim() || null, sellMayOpenShort: this.sellMayOpenShort() }
        : undefined,
    { equal: (a, b) => JSON.stringify(a) === JSON.stringify(b) },
  );

  // ---- what came out. It follows every choice at once
  private readonly checkData = resource({
    params: () => {
      const [session, file, rules] = [this.session.currentId(), this.file(), this.rules()];
      return session && file && rules ? { session, file, rules } : undefined;
    },
    loader: ({ params, abortSignal }) => this.gateway.check(params.session, params.file, params.rules, abortSignal),
  });
  private readonly lastCheck = lastValue(this.checkData, this.file);
  override readonly check = computed(() => (this.missing().length ? null : this.lastCheck()));
  override readonly isChecked = computed(() => this.checkData.hasValue() && !this.checkData.isLoading());
  readonly isBusy = computed(() => this.contentData.isLoading() || this.checkData.isLoading());
  readonly problem = computed(() => {
    const error = this.contentData.error() ?? this.checkData.error();
    return error ? asProblem(error) : null;
  });
  /** Until the rows are checked with the chosen one, the counts still mean nothing. */
  readonly needsTimeZone = computed(() => needsTimeZone(this.check(), this.isBusy() ? null : this.timeZone()));

  // ---- the last questions
  /** Possible duplicates that are separate fills. Another check can have others. */
  readonly kept: WritableSignal<readonly number[]> = linkedSignal({ source: this.check, computation: () => [] });
  readonly choices = computed<ImportChoices>(() => ({ acceptRows: this.kept(), confirmRepeat: this.confirmRepeat(), isDemo: this.isDemo() }));
  protected override readonly canSave = computed(() => canImport(this.check(), this.choices()));

  chooseKind(kind: RowKind): void {
    this.kind.set(kind);
  }

  chooseColumn(field: string, column: string | null): void {
    this.columns.update((now) => Object.fromEntries([...Object.entries(now).filter(([name]) => name !== field), ...(column ? [[field, column]] : [])]));
  }

  saveRejected(): void {
    this.download.save(REJECTED_FILE, tableCsv(this.check()?.rejectedRows ?? [], REJECTED_COLUMNS));
  }

  tryAgain(): void {
    if (this.contentData.error()) this.contentData.reload();
    else this.checkAgain();
  }

  protected override checkAgain(): void {
    this.checkData.reload();
  }

  protected override async send(session: string, file: File): Promise<ImportResult> {
    const done: ImportCounts = await this.gateway.save(session, file, this.rules()!, this.choices());
    return { id: done.id, file: file.name, text: importedText(done) };
  }
}

export const PASTED = 'pasted.fix';

/** A FIX log, as a file or as pasted messages. */
@Injectable()
export class FixImportStore extends AnyImport<FixCheck> {
  private readonly data = resource({
    params: () => {
      const [session, file] = [this.session.currentId(), this.file()];
      return session && file ? { session, file } : undefined;
    },
    loader: ({ params, abortSignal }) => this.gateway.checkFix(params.session, params.file, abortSignal),
  });
  override readonly check = lastValue(this.data, this.file);
  override readonly isChecked = computed(() => this.data.hasValue() && !this.data.isLoading());
  readonly isBusy = this.data.isLoading;
  readonly problem = computed(() => (this.data.error() ? asProblem(this.data.error()) : null));
  protected override readonly canSave = computed(() => !!this.check()?.messages && (!this.check()!.isRepeat || this.confirmRepeat()));

  paste(text: string): void {
    if (text.trim()) this.choose(new File([text], PASTED, { type: 'text/plain' }));
  }

  tryAgain(): void {
    this.checkAgain();
  }

  protected override checkAgain(): void {
    this.data.reload();
  }

  protected override async send(session: string, file: File): Promise<ImportResult> {
    const done = await this.gateway.saveFix(session, file, { acceptRows: [], confirmRepeat: this.confirmRepeat(), isDemo: this.isDemo() });
    return { id: done.id, file: file.name === PASTED ? 'The pasted log' : file.name, text: `Stored ${done.messages.toLocaleString('en-US')} messages and ${done.fills.toLocaleString('en-US')} fills.` };
  }
}
