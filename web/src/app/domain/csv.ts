import { findingTexts } from './blotter-table';
import type { TradeRow } from './trade';

/** A spreadsheet program runs a text that starts like a formula. A quote in front of it stops that. */
function safe(text: string): string {
  return /^[=+\-@\t\r]/.test(text) ? `'${text}` : text;
}

export function toCsv(header: readonly string[], rows: readonly (readonly (string | number | null)[])[]): string {
  const cell = (x: string | number | null) => {
    const text = x === null ? '' : typeof x === 'number' ? String(x) : safe(x);
    return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
  };
  return [header, ...rows].map((line) => line.map(cell).join(',')).join('\r\n') + '\r\n';
}

/** All columns, with full times and plain numbers, whatever the table shows at the moment. */
export function blotterCsv(rows: readonly TradeRow[], pnlLabel: string): string {
  const header = ['Symbol', 'Side', 'Quantity', 'Opened', 'Closed', 'Entry price', 'Exit price', pnlLabel, 'Findings', 'Status', 'Execution', 'Source', 'Broker', 'Strategy'];
  return toCsv(
    header,
    rows.map((r) => [
      r.symbol, r.side, r.quantity.value, r.opened?.full ?? null, r.closed?.full ?? null, r.entry?.value ?? null, r.exit?.value ?? null, r.pnl?.value ?? null,
      findingTexts(r).join('; '), r.status, r.execution.join('; '), r.sources.join('; '), r.broker, r.strategy,
    ]),
  );
}
