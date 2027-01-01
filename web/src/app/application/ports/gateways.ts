import type { FileCheck, FileContent, FileRules, FixCheck, ImportChoices, ImportCounts, NewFindings, RowKind } from '../../domain/import';
import type { Overview } from '../../domain/overview';
import type { AnalysisChoices, AnalysisMatch, AnalysisSelection, Performance } from '../../domain/performance';
import type { AppInfo, Run, Session } from '../../domain/session';
import type { TicketCheck, TicketEntry } from '../../domain/ticket';
import type { Blotter, SourceRecord, Trade } from '../../domain/trade';

/* What the application needs from the API. The classes in `infrastructure/http` do it. They throw a `Problem`. */

export abstract class SessionGateway {
  abstract appInfo(stop?: AbortSignal): Promise<AppInfo>;
  abstract list(stop?: AbortSignal): Promise<readonly Session[]>;
  abstract create(name: string, isPractice: boolean): Promise<Session>;
  abstract delete(sessionId: string): Promise<void>;
  /** The newest first */
  abstract runs(sessionId: string, stop?: AbortSignal): Promise<readonly Run[]>;
}

export abstract class BlotterGateway {
  abstract blotter(sessionId: string, stop?: AbortSignal): Promise<Blotter>;
  abstract trade(sessionId: string, key: string, stop?: AbortSignal): Promise<Trade>;
  abstract records(sessionId: string, key: string, stop?: AbortSignal): Promise<readonly SourceRecord[]>;
  /** Stores an analysis of these trades, or of all of them, and returns its ID. */
  abstract analyse(sessionId: string, keys: readonly string[] | 'all'): Promise<string>;
}

export abstract class OverviewGateway {
  /** With the results of this analysis, or of the newest one */
  abstract overview(sessionId: string, runId: string | null, stop?: AbortSignal): Promise<Overview>;
}

export abstract class PerformanceGateway {
  abstract performance(sessionId: string, runId: string, stop?: AbortSignal): Promise<Performance>;
  /** What a new analysis can be limited to */
  abstract choices(sessionId: string, stop?: AbortSignal): Promise<AnalysisChoices>;
  /** How many trades it would have. Stores nothing. */
  abstract check(sessionId: string, selection: AnalysisSelection, stop?: AbortSignal): Promise<AnalysisMatch>;
  /** Stores an analysis and returns its ID. */
  abstract start(sessionId: string, selection: AnalysisSelection): Promise<string>;
}

/** Nothing is kept between the steps of an import, so each one gets the whole file. */
export abstract class ImportGateway {
  /** Which column probably holds what. Without a kind of row, the file decides. */
  abstract read(sessionId: string, file: File, kind: RowKind | null, stop?: AbortSignal): Promise<FileContent>;
  /** Stores nothing. */
  abstract check(sessionId: string, file: File, rules: FileRules, stop?: AbortSignal): Promise<FileCheck>;
  abstract save(sessionId: string, file: File, rules: FileRules, choices: ImportChoices): Promise<ImportCounts>;
  /** Stores nothing. */
  abstract checkFix(sessionId: string, file: File, stop?: AbortSignal): Promise<FixCheck>;
  abstract saveFix(sessionId: string, file: File, choices: ImportChoices): Promise<{ readonly id: string; readonly messages: number; readonly fills: number }>;
  /** Of the trades that this import brought or changed */
  abstract findings(sessionId: string, importId: string, stop?: AbortSignal): Promise<NewFindings>;
}

export abstract class TicketGateway {
  /** Stores nothing. */
  abstract check(entry: TicketEntry, stop?: AbortSignal): Promise<TicketCheck>;
  /** Returns the key of the trade that it belongs to. */
  abstract save(sessionId: string, entry: TicketEntry, confirmRepeat: boolean): Promise<string>;
  abstract delete(sessionId: string, ticketId: string): Promise<void>;
}
