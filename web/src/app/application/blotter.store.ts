import { computed, effect, inject, Injectable, linkedSignal, resource, signal, untracked } from '@angular/core';

import {
  type BlotterFilter,
  canAnalyse,
  type ColumnName,
  countGroups,
  filterOptions,
  filterRows,
  type FilterName,
  type Group,
  isFiltered,
  NO_FILTER,
  type Sort,
  sortRows,
} from '../domain/blotter-table';
import { blotterCsv } from '../domain/csv';
import { Address, Download, Memory } from './ports/browser';
import { BlotterGateway, TicketGateway } from './ports/gateways';
import { asProblem } from './problem';
import { SessionStore } from './session.store';

export interface Column {
  readonly name: ColumnName;
  readonly label: string;
  /** Shown until the user chooses */
  readonly usual: boolean;
}

/** Symbol and Analysis are always there. */
export const COLUMNS: readonly Column[] = [
  { name: 'quantity', label: 'Quantity', usual: true },
  { name: 'opened', label: 'Opened', usual: true },
  { name: 'closed', label: 'Closed', usual: true },
  { name: 'entry', label: 'Entry', usual: true },
  { name: 'exit', label: 'Exit', usual: true },
  { name: 'pnl', label: 'P&L', usual: true },
  { name: 'findings', label: 'Findings', usual: true },
  { name: 'strategy', label: 'Strategy', usual: true },
  { name: 'broker', label: 'Broker', usual: true },
  { name: 'execution', label: 'Execution', usual: false },
  { name: 'source', label: 'Source', usual: false },
  { name: 'status', label: 'Status', usual: false },
];
const CHOSEN_COLUMNS = 'blotter-columns';
export const PAGE_SIZES = [50, 100, 250];

/** All trades of the open session: what is shown, what is ticked, and the trade that is open at the side. */
@Injectable({ providedIn: 'root' })
export class BlotterStore {
  private readonly gateway = inject(BlotterGateway);
  private readonly tickets = inject(TicketGateway);
  private readonly session = inject(SessionStore);
  private readonly address = inject(Address);
  private readonly memory = inject(Memory);
  private readonly download = inject(Download);

  // ---- all trades
  private readonly data = resource({
    params: () => this.session.currentId() ?? undefined,
    loader: ({ params, abortSignal }) => this.gateway.blotter(params, abortSignal),
  });
  readonly blotter = computed(() => (this.data.hasValue() ? this.data.value() : null));
  readonly rows = computed(() => this.blotter()?.rows ?? []);
  readonly isLoading = computed(() => this.data.isLoading() && !this.data.hasValue());
  readonly problem = computed(() => (this.data.error() ? asProblem(this.data.error()) : null));
  readonly pnlLabel = computed(() => this.blotter()?.pnlLabel ?? 'Net P&L');

  // ---- what is shown. Another session starts without filters
  readonly filter = linkedSignal<string | null, BlotterFilter>({ source: this.session.currentId, computation: () => NO_FILTER });
  readonly sort = signal<Sort | null>(null);
  readonly options = computed(() => filterOptions(this.rows()));
  readonly counts = computed(() => countGroups(this.rows()));
  readonly isFiltered = computed(() => isFiltered(this.filter()));
  readonly found = computed(() => sortRows(filterRows(this.rows(), this.filter()), this.sort()));
  readonly pageSize = signal(PAGE_SIZES[0]!);
  /** Starts again when other rows are shown. */
  readonly page = linkedSignal<unknown, number>({ source: () => [this.filter(), this.sort(), this.pageSize()], computation: () => 0 });
  readonly shown = computed(() => this.found().slice(this.page() * this.pageSize(), (this.page() + 1) * this.pageSize()));
  readonly columns = signal<readonly ColumnName[]>(this.rememberedColumns());

  // ---- what is ticked. A trade that is gone is not ticked any more
  private readonly ticked = signal<ReadonlySet<string>>(new Set());
  readonly selected = computed(() => this.rows().filter((r) => r.status !== 'Unmatched' && this.ticked().has(r.key)));
  readonly canAnalyse = computed(() => canAnalyse(this.selected()));
  private readonly tickable = computed(() => this.found().filter((r) => r.status !== 'Unmatched'));
  readonly allTicked = computed(() => this.tickable().length > 0 && this.tickable().every((r) => this.ticked().has(r.key)));
  readonly someTicked = computed(() => !this.allTicked() && this.tickable().some((r) => this.ticked().has(r.key)));

  // ---- the trade at the side
  readonly openKey = computed(() => this.address.place().trade);
  private readonly opened = computed(() => {
    const [session, key] = [this.session.currentId(), this.openKey()];
    return session && key ? { session, key } : undefined;
  });
  private readonly tradeData = resource({
    params: () => this.opened(),
    loader: ({ params, abortSignal }) => this.gateway.trade(params.session, params.key, abortSignal),
  });
  private readonly recordData = resource({
    params: () => this.opened(),
    loader: ({ params, abortSignal }) => this.gateway.records(params.session, params.key, abortSignal),
  });
  readonly trade = computed(() => (this.tradeData.hasValue() ? this.tradeData.value() : null));
  readonly tradeProblem = computed(() => (this.tradeData.error() ? asProblem(this.tradeData.error()) : null));
  readonly records = computed(() => (this.recordData.hasValue() ? this.recordData.value() : null));
  readonly recordsProblem = computed(() => (this.recordData.error() ? asProblem(this.recordData.error()) : null));
  /** The row stays marked also when the address names another fill of the same trade. */
  readonly openRow = computed(() => this.trade()?.row.key ?? this.openKey());

  constructor() {
    effect(() => {
      this.session.currentId();
      untracked(() => this.ticked.set(new Set()));
    });
  }

  // ---- actions
  search(symbol: string): void {
    this.filter.update((f) => ({ ...f, symbol }));
  }

  showGroup(group: Group): void {
    this.filter.update((f) => ({ ...f, group }));
  }

  choose(name: FilterName, values: readonly string[]): void {
    this.filter.update((f) => ({ ...f, chosen: { ...f.chosen, [name]: values } }));
  }

  /** Only the trades with this finding, or with any. */
  showFinding(name: string | null): void {
    this.filter.set(name ? { ...NO_FILTER, chosen: { ...NO_FILTER.chosen, findings: [name] } } : { ...NO_FILTER, group: 'review' });
  }

  clearFilters(): void {
    this.filter.set(NO_FILTER);
  }

  toggleColumn(name: ColumnName): void {
    this.columns.update((shown) => COLUMNS.map((c) => c.name).filter((x) => (x === name ? !shown.includes(x) : shown.includes(x))));
    this.memory.write(CHOSEN_COLUMNS, this.columns().join(','));
  }

  tick(key: string): void {
    this.ticked.update((keys) => {
      const next = new Set(keys);
      if (!next.delete(key)) next.add(key);
      return next;
    });
  }

  /** All trades that the filters let through, also those on other pages. */
  tickAll(): void {
    const all = this.allTicked();
    this.ticked.update((keys) => {
      const next = new Set(keys);
      for (const r of this.tickable()) if (all) next.delete(r.key); else next.add(r.key);
      return next;
    });
  }

  clearTicks(): void {
    this.ticked.set(new Set());
  }

  isTicked(key: string): boolean {
    return this.ticked().has(key);
  }

  open(key: string): void {
    this.address.change({ trade: key });
  }

  close(): void {
    this.address.change({ trade: null });
  }

  /** Stores an analysis of the ticked trades and opens it. */
  async analyse(): Promise<void> {
    const session = this.session.currentId();
    if (!session || !this.canAnalyse()) return;
    const run = await this.gateway.analyse(session, this.selected().map((r) => r.key));
    this.clearTicks();
    this.session.reloadRuns();
    this.address.open('/performance', { run, trade: null });
  }

  /** Stores an analysis of all trades of the session and shows it. */
  async analyseAll(): Promise<void> {
    const session = this.session.currentId();
    if (!session) return;
    const run = await this.gateway.analyse(session, 'all');
    this.session.reloadRuns();
    this.address.open('/overview', { run, trade: null });
  }

  async deleteTicket(ticketId: string): Promise<void> {
    const session = this.session.currentId();
    if (!session) return;
    await this.tickets.delete(session, ticketId);
    // The trade may still be there, for example when only its closing order was deleted
    this.close();
    this.reload();
  }

  /** From another page: an old filter could hide the trade. */
  showTrade(key: string): void {
    this.clearFilters();
    this.address.open('/blotter', { trade: key });
  }

  /** After a ticket was saved, on whatever page. */
  showSaved(key: string): void {
    this.reload();
    if (this.openKey() === key) this.reloadTrade();
    this.showTrade(key);
  }

  reload(): void {
    this.data.reload();
  }

  reloadTrade(): void {
    this.tradeData.reload();
    this.recordData.reload();
  }

  saveCsv(): void {
    this.download.save('blotter.csv', blotterCsv(this.found(), this.pnlLabel()));
  }

  private rememberedColumns(): readonly ColumnName[] {
    const saved = this.memory.read(CHOSEN_COLUMNS)?.split(',');
    return COLUMNS.filter((c) => (saved ? saved.includes(c.name) : c.usual)).map((c) => c.name);
  }
}
