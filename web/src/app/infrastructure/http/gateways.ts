import { inject, Injectable } from '@angular/core';

import { BlotterGateway, ImportGateway, OverviewGateway, PerformanceGateway, SessionGateway, TicketGateway } from '../../application/ports/gateways';
import type { FileCheck, FileContent, FileRules, FixCheck, ImportChoices, ImportCounts, NewFindings, RowKind } from '../../domain/import';
import type { Overview } from '../../domain/overview';
import type { AnalysisChoices, AnalysisMatch, AnalysisSelection, Performance } from '../../domain/performance';
import type { AppInfo, Run, Session } from '../../domain/session';
import type { TicketCheck, TicketEntry } from '../../domain/ticket';
import type { Blotter, SourceRecord, Trade } from '../../domain/trade';
import { Api, path } from './api';

@Injectable()
export class HttpSessionGateway extends SessionGateway {
  private readonly api = inject(Api);

  override appInfo(stop?: AbortSignal): Promise<AppInfo> {
    return this.api.get('/app', stop);
  }
  override list(stop?: AbortSignal): Promise<readonly Session[]> {
    return this.api.get('/sessions', stop);
  }
  override create(name: string, isPractice: boolean): Promise<Session> {
    return this.api.post('/sessions', { name, isPractice });
  }
  override delete(sessionId: string): Promise<void> {
    return this.api.delete(path`/sessions/${sessionId}`);
  }
  override runs(sessionId: string, stop?: AbortSignal): Promise<readonly Run[]> {
    return this.api.get(path`/sessions/${sessionId}/runs`, stop);
  }
}

@Injectable()
export class HttpBlotterGateway extends BlotterGateway {
  private readonly api = inject(Api);

  override blotter(sessionId: string, stop?: AbortSignal): Promise<Blotter> {
    return this.api.get(path`/sessions/${sessionId}/blotter`, stop);
  }
  override trade(sessionId: string, key: string, stop?: AbortSignal): Promise<Trade> {
    return this.api.get(path`/sessions/${sessionId}/trades/${key}`, stop);
  }
  override records(sessionId: string, key: string, stop?: AbortSignal): Promise<readonly SourceRecord[]> {
    return this.api.get(path`/sessions/${sessionId}/trades/${key}/records`, stop);
  }
  override async analyse(sessionId: string, trades: readonly string[] | 'all'): Promise<string> {
    return (await this.api.post<{ id: string }>(path`/sessions/${sessionId}/runs`, trades === 'all' ? {} : { trades })).id;
  }
}

@Injectable()
export class HttpOverviewGateway extends OverviewGateway {
  private readonly api = inject(Api);

  override overview(sessionId: string, runId: string | null, stop?: AbortSignal): Promise<Overview> {
    return this.api.get(path`/sessions/${sessionId}/overview` + (runId ? path`?run=${runId}` : ''), stop);
  }
}

@Injectable()
export class HttpPerformanceGateway extends PerformanceGateway {
  private readonly api = inject(Api);

  override performance(sessionId: string, runId: string, stop?: AbortSignal): Promise<Performance> {
    return this.api.get(path`/sessions/${sessionId}/runs/${runId}`, stop);
  }
  override choices(sessionId: string, stop?: AbortSignal): Promise<AnalysisChoices> {
    return this.api.get(path`/sessions/${sessionId}/runs/choices`, stop);
  }
  override check(sessionId: string, selection: AnalysisSelection, stop?: AbortSignal): Promise<AnalysisMatch> {
    return this.api.post(path`/sessions/${sessionId}/runs/check`, selection, stop);
  }
  override async start(sessionId: string, selection: AnalysisSelection): Promise<string> {
    return (await this.api.post<{ id: string }>(path`/sessions/${sessionId}/runs`, { selection })).id;
  }
}

/** A file is sent as it is. What belongs to it goes beside it as JSON, because a form has only text. */
function form(file: File, more: Readonly<Record<string, string>> = {}): FormData {
  const data = new FormData();
  data.append('file', file);
  for (const [name, value] of Object.entries(more)) data.append(name, value);
  return data;
}

@Injectable()
export class HttpImportGateway extends ImportGateway {
  private readonly api = inject(Api);

  override read(sessionId: string, file: File, kind: RowKind | null, stop?: AbortSignal): Promise<FileContent> {
    return this.api.post(path`/sessions/${sessionId}/imports/read`, form(file, kind ? { profile: kind } : {}), stop);
  }
  override check(sessionId: string, file: File, rules: FileRules, stop?: AbortSignal): Promise<FileCheck> {
    return this.api.post(path`/sessions/${sessionId}/imports/check`, form(file, { rules: JSON.stringify(rules) }), stop);
  }
  override save(sessionId: string, file: File, rules: FileRules, choices: ImportChoices): Promise<ImportCounts> {
    return this.api.post(path`/sessions/${sessionId}/imports`, form(file, { rules: JSON.stringify(rules), choices: JSON.stringify(choices) }));
  }
  override checkFix(sessionId: string, file: File, stop?: AbortSignal): Promise<FixCheck> {
    return this.api.post(path`/sessions/${sessionId}/imports/fix/check`, form(file), stop);
  }
  override saveFix(sessionId: string, file: File, choices: ImportChoices): Promise<{ readonly id: string; readonly messages: number; readonly fills: number }> {
    return this.api.post(path`/sessions/${sessionId}/imports/fix`, form(file, { choices: JSON.stringify(choices) }));
  }
  override findings(sessionId: string, importId: string, stop?: AbortSignal): Promise<NewFindings> {
    return this.api.get(path`/sessions/${sessionId}/imports/${importId}/findings`, stop);
  }
}

@Injectable()
export class HttpTicketGateway extends TicketGateway {
  private readonly api = inject(Api);

  override check(entry: TicketEntry, stop?: AbortSignal): Promise<TicketCheck> {
    return this.api.post('/tickets/check', entry, stop);
  }
  override async save(sessionId: string, ticket: TicketEntry, confirmRepeat: boolean): Promise<string> {
    return (await this.api.post<{ key: string }>(path`/sessions/${sessionId}/tickets`, { ticket, confirmRepeat })).key;
  }
  override delete(sessionId: string, ticketId: string): Promise<void> {
    return this.api.delete(path`/sessions/${sessionId}/tickets/${ticketId}`);
  }
}
