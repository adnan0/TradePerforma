import { HttpClient, HttpErrorResponse, type HttpInterceptorFn } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { lastValueFrom, type Observable, fromEvent, takeUntil } from 'rxjs';

import { NO_ANSWER, Problem } from '../../application/problem';

/** A page at another address cannot send this header, so the API knows that the request comes from here. It is sent to the API only. */
export const ownHeader: HttpInterceptorFn = (request, next) => next(request.url.startsWith('/api/') ? request.clone({ setHeaders: { 'X-Trade-Performer': '1' } }) : request);

interface ErrorBody {
  readonly code: string;
  readonly message: string;
  readonly reasons: readonly string[];
}

const isErrorBody = (x: unknown): x is ErrorBody => typeof x === 'object' && x !== null && 'code' in x && 'message' in x && typeof x.message === 'string';

function toProblem(error: unknown): unknown {
  if (!(error instanceof HttpErrorResponse)) return error;
  if (isErrorBody(error.error)) return new Problem(error.error.code, error.error.message, error.error.reasons ?? []);
  return error.status === 0 || error.status >= 502 ? NO_ANSWER : new Problem('UNEXPECTED', 'The app gave an answer that this page cannot read. Reload the page and try again.');
}

/** An address in which every value is encoded, so that none can lead to another one. */
export const path = (parts: TemplateStringsArray, ...values: readonly string[]) => String.raw({ raw: parts }, ...values.map(encodeURIComponent));

/** Requests to the API of this app. Every error becomes a `Problem` with a message for the user. */
@Injectable({ providedIn: 'root' })
export class Api {
  private readonly http = inject(HttpClient);

  get<T>(path: string, stop?: AbortSignal): Promise<T> {
    return this.answer(this.http.get<T>(`/api${path}`), stop);
  }

  post<T>(path: string, body: unknown, stop?: AbortSignal): Promise<T> {
    return this.answer(this.http.post<T>(`/api${path}`, body), stop);
  }

  async delete(path: string): Promise<void> {
    await this.answer(this.http.delete(`/api${path}`));
  }

  private async answer<T>(request: Observable<T>, stop?: AbortSignal): Promise<T> {
    try {
      return await lastValueFrom(stop ? request.pipe(takeUntil(fromEvent(stop, 'abort'))) : request);
    } catch (error) {
      throw toProblem(error);
    }
  }
}
