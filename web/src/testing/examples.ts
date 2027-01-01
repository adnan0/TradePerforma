import { signal } from '@angular/core';

import { Address, Download, Memory, type Place } from '../app/application/ports/browser';
import { BlotterGateway, ImportGateway, OverviewGateway, SessionGateway, TicketGateway } from '../app/application/ports/gateways';
import type { FileCheck, FileContent, FixCheck, NewFindings } from '../app/domain/import';
import type { Overview, SessionResults } from '../app/domain/overview';
import type { Algorithm, AppInfo, Session } from '../app/domain/session';
import type { LegDraft, TicketDraft } from '../app/domain/ticket';
import type { Blotter, Trade, TradeRow } from '../app/domain/trade';

export const figure = (value: number | null, text = String(value)) => ({ value, text });
export const moment = (at: string, text = at.slice(0, 16).replace('T', ' ')) => ({ at, text, full: at });

export const row = (more: Partial<TradeRow> = {}): TradeRow => ({
  key: 'one', symbol: 'AAPL', side: 'Long', status: 'Closed', quantity: figure(100), opened: moment('2026-12-10T10:00:00-05:00'), closed: moment('2026-12-10T10:30:00-05:00'),
  entry: figure(238.1, '$238.10'), exit: figure(238.3, '$238.30'), pnl: figure(18, '+$18.00'), findings: [], check: 'checked', execution: ['Manual'], executionFilter: ['Manual'],
  sources: ['File'], broker: 'Broker A', strategy: 'ORB-1', isDemo: false, ...more,
});

export const ROWS: readonly TradeRow[] = [
  row({ key: 'a', symbol: 'AAPL', pnl: figure(18, '+$18.00') }),
  row({ key: 'b', symbol: 'MSFT', side: 'Short', pnl: figure(-40, '−$40.00'), findings: [{ name: 'High slippage', level: 'review' }, { name: 'Early exit', level: 'info' }], broker: 'Broker B' }),
  row({ key: 'c', symbol: 'TSLA', status: 'Open', closed: null, exit: null, pnl: null, strategy: null, sources: ['Entered'], execution: ['VWAP'], executionFilter: ['Algorithm', 'VWAP'] }),
  row({ key: 'd', symbol: 'AMD', status: 'Unmatched', opened: null, pnl: null, check: 'not-checked', broker: null }),
];
export const blotter = (rows = ROWS): Blotter => ({ pnlLabel: 'Net P&L', rows, hasDemo: false, problem: null });

const line = (label: string, value: number, text: string) => ({ label, value: figure(value, text), note: '', meaning: `What ${label} means`, signed: false });
export const trade = (more: Partial<Trade> = {}): Trade => ({
  row: ROWS[1]!, pnlLabel: 'Net P&L', headline: '10 Dec 10:00 to 10:30, held 30 min',
  check: {
    points: [{ title: 'High slippage', text: 'Slippage of 9 bps is above the normal range.', level: 'review' }, { title: 'Fill prices', text: 'Within the market prices', level: 'ok' }],
    nothingFound: null, skipped: [{ title: 'Limits', text: 'No limit is set', level: 'skipped' }], together: [], again: null,
  },
  advice: null,
  analysis: {
    charts: [{
      day: '2026-12-10', points: [0, 10, 20, 30].map((i) => ({ minute: 600 + i, time: `10:${String(i).padStart(2, '0')}`, close: 50 + i / 10, high: 50.2 + i / 10, low: 49.9 + i / 10 })),
      fills: [{ minute: 600, time: '10:00:05', price: 50, priceText: '$50.00', quantity: '100', side: 'Sell', label: 'Entry' }, { minute: 630, time: '10:30:10', price: 53, priceText: '$53.00', quantity: '100', side: 'Buy', label: 'Exit' }],
    }],
    chartNote: 'Source: example', result: [line('Gross P&L', -38, '−$38.00')],
    slippage: { verdict: 'above', label: 'Above normal', text: 'The fills were **9 bps** worse, and more.', slippage: figure(9, '9 bps'), expected: figure(2, '2 bps'), low: figure(-3, '−3 bps'), high: figure(5, '5 bps'), notes: [] },
    slippageNote: '', scores: [line('Entry timing', 62.4, '62.4')], measures: [line('Arrival slippage', 9, '9 bps')], timingNote: 'Timing looks back.', market: [], warnings: [],
  },
  problem: null, fills: [], details: [], algorithms: [], recordsLabel: 'File rows', tickets: [], closing: null, ...more,
});

const COLUMNS = ['ticker', 'action', 'qty', 'price', 'time', 'note'];
const field = (name: string, label: string, column: string | null, required = true, options: string[] = []) => ({ name, label, required, column, options });
export const content = (more: Partial<FileContent> = {}): FileContent => ({
  rows: 7, columns: COLUMNS, profile: 'EXECUTION', timeZone: null,
  fields: [
    field('symbol', 'Symbol', 'ticker'), field('side', 'Side', 'action'), field('quantity', 'Quantity', 'qty'), field('price', 'Price', 'price'), field('executed_at', 'Time of the fill', 'time'),
    field('fees', 'Fees', null, false), field('trader', 'Trader', null, false),
  ],
  firstRows: [{ ticker: 'ARM', action: 'BUY', qty: '28', price: '226.27', time: '2026-08-03 09:55:04', note: '' }], ...more,
});
export const rejected = (row: number, code = 'INVALID_VALUE') => ({ row, field: 'quantity', value: '=-5', reason: 'quantity must be greater than 0', code, title: 'Quantity: −5', text: 'Quantity must be greater than 0.' });
export const fileCheck = (more: Partial<FileCheck> = {}): FileCheck => ({
  accepted: 2, rejected: 1, duplicates: 1, candidates: [], feesMissing: false, isRepeat: false, rejectedRows: [rejected(6)],
  firstRows: [{ time: '2026-08-03 09:55:04', symbol: 'ARM', side: 'Buy', quantity: figure(28, '28'), price: figure(226.27, '$226.27'), fees: figure(0.45, '$0.45'), session: 'Opening', broker: 'Broker C', strategy: 'N/A' }], ...more,
});
export const fixCheck = (more: Partial<FixCheck> = {}): FixCheck => ({
  summary: '3 messages in FIX 4.4 make 1 order.', messages: 3, valid: 2, rejected: 1, repeats: 0, isRepeat: false, warnings: ['Message 2: No execution found'],
  notUsed: [{ title: '1 message with a wrong checksum.', text: 'Changed or cut off on the way.', level: 'review' }],
  orders: [{ order: 'F1', symbol: 'AAPL', side: 'Buy', status: 'Filled', ordered: figure(200, '200'), filled: figure(200, '200'), averagePrice: figure(330.34, '$330.34'), fills: 2, sent: '2026-12-10 10:00:00', notes: '' }],
  lines: [1, 2, 3].map((number) => ({ number, type: number === 1 ? 'D' : '8', result: number === 3 ? 'Bad checksum' : 'Valid', reason: '', order: 'F1' })), ...more,
});
export const newFindings = (more: Partial<NewFindings> = {}): NewFindings => ({
  summary: '2 trades analysed. 1 has findings.', missingPrices: '', problem: null,
  findings: [{ key: 'b', symbol: 'MSFT', opened: moment('2026-12-10T10:00:00-05:00', '10 Dec 10:00'), name: 'High slippage', level: 'review', text: 'Slippage of 9 bps is above the normal range.' }], ...more,
});

export const results = (more: Partial<SessionResults> = {}): SessionResults => ({
  runId: 'r2', pnlLabel: 'Net P&L', total: figure(60, '+$60.00'), facts: [{ code: 'Closed trades', name: '4' }, { code: 'Fees', name: '$2.00' }],
  curve: {
    totals: [-20, 80, 30, 60], highest: { trade: 2, text: '$80.00 on 1 Sep' }, words: 'Cumulative net P&L of 4 closed trades.',
    days: [{ day: '2026-08-31', text: '31 Aug, −$20.00', trades: 1 }, { day: '2026-09-01', text: '1 Sep, $30.00', trades: 3 }, { day: '2026-10-02', text: '2 Oct, $60.00', trades: 4 }],
  },
  review: '**2 of 5** trades have findings.',
  findings: [{ name: 'High slippage', level: 'review', count: 2, inBlotter: true }, { name: 'Possible strategy drift', level: 'info', count: 1, inBlotter: false }],
  figures: [{ ...line('Win rate', 50, '50%'), note: '2 of 4 trades' }, { ...line('Average per trade', 15, '+$15.00'), signed: true }],
  strategies: [{ name: 'ORB-1', pnl: figure(90, '+$90.00'), trades: '2 trades' }, { name: 'MR-2', pnl: figure(-30, '−$30.00'), trades: '2 trades' }],
  strategiesNote: 'Chance can explain this.', isDemo: false, isOutdated: false, ...more,
});
export const overview = (more: Partial<Overview> = {}): Overview => ({
  results: results(), nextStep: null, tickets: 2,
  imports: [{ id: 'i1', file: 'fills.csv', format: 'CSV', status: 'Imported', isStored: true, accepted: 1104, rejected: 1, duplicates: 0, imported: moment('2026-12-30T00:49:00Z', '30 Dec 00:49'), isDemo: false }],
  runs: [['r2', true], ['r1', true], ['e1', false]].map(([id, isAnalysis]) => ({
    id: String(id), isAnalysis: !!isAnalysis, started: moment('2026-12-30T00:49:00Z', `Run ${id}`), type: isAnalysis ? 'Trade analysis' : 'Event comparison', status: 'Completed', notices: 0,
  })),
  ...more,
});

const setting = (name: string, label: string, kind: Algorithm['settings'][number]['kind'], more = {}) => ({ name, label, kind, required: false, help: '', choices: [], ...more });
export const ALGORITHMS: readonly Algorithm[] = [
  { code: '1', name: 'VWAP', text: 'Follows the usual volume.', settings: [setting('StartTime', 'Start time', 'TIME'), setting('MaxPercent', 'Max % of volume', 'PERCENT')] },
  { code: '1004', name: 'Iceberg', text: 'Shows a part.', settings: [setting('DisplaySize', 'Shown quantity', 'SHARES', { required: true }), setting('Style', 'Style', 'CHOICE', { choices: ['Passive', 'Urgent'] })] },
];
export const settingsOf = (code: string) => ALGORITHMS.find((a) => a.code === code)?.settings ?? [];
export const INFO: AppInfo = {
  role: 'user', timeZone: 'America/New_York', disclaimer: 'For information only.', uploadMaxMb: 25, historicalEvents: false,
  sides: [{ code: 'BUY', name: 'Buy' }, { code: 'SELL', name: 'Sell' }, { code: 'SELL_SHORT', name: 'Sell short' }],
  orderTypes: [{ code: '1', name: 'Market' }, { code: '2', name: 'Limit' }, { code: '3', name: 'Stop' }, { code: '4', name: 'Stop limit' }], algorithms: ALGORITHMS,
};
export const session = (id: string, more: Partial<Session> = {}): Session => ({ id, name: `Session ${id}`, isPractice: false, createdAt: moment('2026-12-01T10:00:00Z'), ...more });

export const order = (more: Partial<LegDraft> = {}): LegDraft => ({
  price: '125.7637', filledAt: '2026-12-11T10:42:05', orderType: '1', limitPrice: '', stopPrice: '', orderTime: '', fees: '', execId: '', algorithm: null, settings: {}, ...more,
});
export const draft = (more: Partial<TicketDraft> = {}): TicketDraft => ({
  symbol: 'NVDA', side: 'BUY', quantity: '1,000', broker: '', strategy: '', entry: order(), exit: null, plannedStop: '', plannedTarget: '', ...more,
});

// ---- stand-ins for the ports
export class FakeAddress extends Address {
  override readonly place = signal<Place>({ session: null, run: null, trade: null });
  readonly opened: { page: string; more: unknown }[] = [];
  override change(place: Partial<Place>) {
    this.place.update((now) => ({ ...now, ...place }));
  }
  override open(page: string, place: Partial<Place> = {}, more: Readonly<Record<string, string>> = {}) {
    this.opened.push({ page, more });
    this.change(place);
  }
}

export class FakeMemory extends Memory {
  readonly kept = new Map<string, string>();
  override read = (name: string) => this.kept.get(name) ?? null;
  override write = (name: string, value: string) => void this.kept.set(name, value);
}

export class FakeDownload extends Download {
  readonly files: [string, string][] = [];
  override save = (name: string, content: string) => void this.files.push([name, content]);
}

export class FakeSessions extends SessionGateway {
  sessions: Session[] = [session('s1'), session('s2')];
  override appInfo = vi.fn(() => Promise.resolve(INFO));
  override list = vi.fn(() => Promise.resolve<readonly Session[]>(this.sessions));
  override create = vi.fn((name: string, isPractice: boolean) => Promise.resolve(session('new', { name, isPractice })));
  override delete = vi.fn(() => Promise.resolve());
  override runs = vi.fn(() => Promise.resolve([{ id: 'r2', startedAt: moment('2026-12-30T00:49:00Z'), label: 'Newest' }, { id: 'r1', startedAt: moment('2026-12-29T00:49:00Z'), label: 'Older' }]));
}

export class FakeBlotter extends BlotterGateway {
  override blotter = vi.fn(() => Promise.resolve(blotter()));
  override trade = vi.fn(() => Promise.resolve(trade()));
  override records = vi.fn(() => Promise.resolve([{ title: 'Row 2', time: '', fields: [{ tag: '', name: 'symbol', value: 'MSFT', meaning: '', main: true }] }]));
  override analyse = vi.fn(() => Promise.resolve('r3'));
}

export class FakeTickets extends TicketGateway {
  override check = vi.fn(() => Promise.resolve({ problems: [] as string[], messages: [{ title: 'Execution report', time: '', fields: [{ tag: '55', name: 'Symbol', value: 'NVDA', meaning: '', main: true }] }] }));
  override save = vi.fn(() => Promise.resolve('new-trade'));
  override delete = vi.fn(() => Promise.resolve());
}

export class FakeOverview extends OverviewGateway {
  override overview = vi.fn<OverviewGateway['overview']>(() => Promise.resolve(overview()));
}

export class FakeImports extends ImportGateway {
  override read = vi.fn<ImportGateway['read']>(() => Promise.resolve(content()));
  override check = vi.fn<ImportGateway['check']>(() => Promise.resolve(fileCheck()));
  override save = vi.fn<ImportGateway['save']>(() => Promise.resolve({ id: 'i9', accepted: 2, rejected: 4, duplicates: 1 }));
  override checkFix = vi.fn<ImportGateway['checkFix']>(() => Promise.resolve(fixCheck()));
  override saveFix = vi.fn<ImportGateway['saveFix']>(() => Promise.resolve({ id: 'i9', messages: 1442, fills: 2 }));
  override findings = vi.fn<ImportGateway['findings']>(() => Promise.resolve(newFindings()));
}

/** The texts of an element with one space between them, as a reader sees them. */
export function wordsOf(place: Element | null | undefined): string {
  if (!place) return '';
  const [found, walker] = [[] as string[], document.createTreeWalker(place, NodeFilter.SHOW_TEXT)];
  while (walker.nextNode()) found.push(walker.currentNode.textContent!.replace(/\s+/g, ' ').trim());
  return found.filter(Boolean).join(' ');
}

export const fakes = () => ({ address: new FakeAddress(), memory: new FakeMemory(), download: new FakeDownload(), sessions: new FakeSessions(), trades: new FakeBlotter(), tickets: new FakeTickets(), overview: new FakeOverview(), imports: new FakeImports() });
export const provideFakes = (f: ReturnType<typeof fakes>) => [
  { provide: Address, useValue: f.address }, { provide: Memory, useValue: f.memory }, { provide: Download, useValue: f.download },
  { provide: SessionGateway, useValue: f.sessions }, { provide: BlotterGateway, useValue: f.trades }, { provide: TicketGateway, useValue: f.tickets },
  { provide: OverviewGateway, useValue: f.overview }, { provide: ImportGateway, useValue: f.imports },
];
