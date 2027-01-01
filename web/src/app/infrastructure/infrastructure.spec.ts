import { HttpClient, provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';

import { Problem } from '../application/problem';
import { LocalMemory, RouterAddress } from './browser/browser';
import { Api, ownHeader } from './http/api';
import { HttpBlotterGateway, HttpImportGateway, HttpOverviewGateway, HttpPerformanceGateway, HttpTicketGateway } from './http/gateways';

let http: HttpTestingController;
beforeEach(() => {
  TestBed.configureTestingModule({
    providers: [provideHttpClient(withInterceptors([ownHeader])), provideHttpClientTesting(), provideRouter([{ path: '**', children: [] }]), HttpBlotterGateway, HttpTicketGateway, HttpOverviewGateway, HttpImportGateway, HttpPerformanceGateway, RouterAddress, LocalMemory],
  });
  http = TestBed.inject(HttpTestingController);
});
afterEach(() => http.verify());

describe('a request', () => {
  it('has the header of this website, and sends it to the API only', () => {
    void TestBed.inject(Api).get('/app');
    expect(http.expectOne('/api/app').request.headers.get('X-Trade-Performer')).toBe('1');
    TestBed.inject(HttpClient).get('https://example.com/api/app').subscribe();
    expect(http.expectOne('https://example.com/api/app').request.headers.has('X-Trade-Performer')).toBe(false);
  });

  it.each([
    [{ code: 'DATABASE_UNAVAILABLE', message: 'The database does not answer.', reasons: ['x'] }, 503, 'DATABASE_UNAVAILABLE'],
    ['<html>Bad gateway</html>', 502, 'NO_ANSWER'],
    ['<html>secret trace</html>', 500, 'UNEXPECTED'],
  ])('turns an error into a problem for the user', async (body, status, code) => {
    const answer = TestBed.inject(Api).get('/app').catch((e: unknown) => e);
    http.expectOne('/api/app').flush(body, { status, statusText: 'Error' });
    const problem = (await answer) as Problem;
    expect([problem instanceof Problem, problem.code]).toEqual([true, code]);
    expect(problem.message).not.toContain('secret');
  });

  it('says that the app does not answer', async () => {
    const answer = TestBed.inject(Api).get('/app').catch((e: unknown) => e);
    http.expectOne('/api/app').error(new ProgressEvent('error'));
    expect(((await answer) as Problem).code).toBe('NO_ANSWER');
  });

  it('is stopped when nobody waits for the answer any more', () => {
    const stop = new AbortController();
    void TestBed.inject(Api).get('/app', stop.signal).catch(() => null);
    const request = http.expectOne('/api/app');
    stop.abort();
    expect(request.cancelled).toBe(true);
  });
});

it('every key in an address is encoded', () => {
  void TestBed.inject(HttpBlotterGateway).trade('s/1', 'a?b');
  http.expectOne('/api/sessions/s%2F1/trades/a%3Fb');
});

it('an analysis is of the chosen trades, or of all', () => {
  const trades = TestBed.inject(HttpBlotterGateway);
  void trades.analyse('s1', ['a']);
  void trades.analyse('s1', 'all');
  expect(http.match('/api/sessions/s1/runs').map((r) => r.request.body as unknown)).toEqual([{ trades: ['a'] }, {}]);
  void TestBed.inject(HttpOverviewGateway).overview('s1', null);
  void TestBed.inject(HttpOverviewGateway).overview('s1', 'r/1');
  expect([http.match('/api/sessions/s1/overview').length, http.match('/api/sessions/s1/overview?run=r%2F1').length]).toEqual([1, 1]);
});

it('an import sends the whole file with each step, and the entries beside it', () => {
  const [imports, file] = [TestBed.inject(HttpImportGateway), new File(['x'], 'fills.csv')];
  const rules = { profile: 'EXECUTION', mapping: { symbol: 'ticker' }, timeZone: null, dateFormat: null, sellMayOpenShort: false } as const;
  const choices = { acceptRows: [3], confirmRepeat: false, isDemo: true };
  const sent = (path: string) => Object.fromEntries((http.expectOne(`/api/sessions/s1/imports${path}`).request.body as FormData).entries());
  void imports.read('s1', file, null);
  expect(Object.keys(sent('/read'))).toEqual(['file']);
  void imports.read('s1', file, 'ROUND_TRIP');
  expect(sent('/read')['profile']).toBe('ROUND_TRIP');
  void imports.check('s1', file, rules);
  expect(JSON.parse(sent('/check')['rules'] as string)).toEqual(rules);
  void imports.save('s1', file, rules, choices);
  const saved = sent('');
  expect([(saved['file'] as File).name, JSON.parse(saved['choices'] as string)]).toEqual(['fills.csv', choices]);
  void imports.checkFix('s1', file);
  expect(Object.keys(sent('/fix/check'))).toEqual(['file']);
  void imports.saveFix('s1', file, choices);
  expect(Object.keys(sent('/fix'))).toEqual(['file', 'choices']);
  void imports.findings('s1', 'i1');
  http.expectOne('/api/sessions/s1/imports/i1/findings');
});

it('a ticket is sent with the answer to the question about repeats', () => {
  void TestBed.inject(HttpTicketGateway).save('s1', { reference: 'TP1' } as never, true);
  expect(http.expectOne('/api/sessions/s1/tickets').request.body).toEqual({ ticket: { reference: 'TP1' }, confirmRepeat: true });
});

it('the address keeps what is not changed', async () => {
  const [router, address] = [TestBed.inject(Router), TestBed.inject(RouterAddress)];
  await router.navigateByUrl('/blotter?session=s1&trade=t1');
  expect(address.place()).toEqual({ session: 's1', run: null, trade: 't1', tab: null, view: null });
  address.change({ trade: null });
  await vi.waitFor(() => expect(router.url).toBe('/blotter?session=s1'));
  address.open('/assistant', {}, { question: 'Why?' });
  await vi.waitFor(() => expect(router.url).toBe('/assistant?session=s1&question=Why%3F'));
});

it('the tab stays after a reload, and another page starts without it', async () => {
  const [router, address] = [TestBed.inject(Router), TestBed.inject(RouterAddress)];
  await router.navigateByUrl('/performance?session=s1');
  address.change({ tab: 'breakdown', view: 'broker' }, { replace: true });
  await vi.waitFor(() => expect(router.url).toBe('/performance?session=s1&tab=breakdown&view=broker'));
  expect([address.place().tab, address.place().view]).toEqual(['breakdown', 'broker']);
  address.open('/blotter', { trade: 't1' });
  await vi.waitFor(() => expect(router.url).toBe('/blotter?session=s1&trade=t1'));
});

it('an analysis is read, and a new one is sent with its selection', async () => {
  const runs = TestBed.inject(HttpPerformanceGateway);
  const selection = { files: ['f1'], tickets: false, start: null, end: null, symbols: ['AAPL'], strategies: [], brokers: [], startingEquity: '100000', lossLimit: null };
  void runs.performance('s1', 'r1');
  http.expectOne('/api/sessions/s1/runs/r1');
  void runs.choices('s1');
  http.expectOne('/api/sessions/s1/runs/choices');
  void runs.check('s1', selection);
  expect(http.expectOne('/api/sessions/s1/runs/check').request.body).toEqual(selection);
  const made = runs.start('s1', selection);
  const request = http.expectOne('/api/sessions/s1/runs');
  expect(request.request.body).toEqual({ selection });
  request.flush({ id: 'r9' });
  expect(await made).toBe('r9');
});

it('a change while another page is being opened belongs to that page', async () => {
  const [router, address] = [TestBed.inject(Router), TestBed.inject(RouterAddress)];
  await router.navigateByUrl('/overview?run=r1');
  // After a new session, the address gets its session while the next page is still loading
  address.open('/import', { session: 's2', run: null });
  address.change({ session: 's2', run: null, trade: null }, { replace: true });
  await vi.waitFor(() => expect(router.url).toBe('/import?session=s2'));
  address.open('/blotter');
  address.change({ trade: 't1' });
  await vi.waitFor(() => expect(router.url).toBe('/blotter?session=s2&trade=t1'));
});

it('a choice counts also when the browser keeps nothing', () => {
  const refuse = () => {
    throw new Error('refused');
  };
  vi.spyOn(Storage.prototype, 'getItem').mockImplementation(refuse);
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(refuse);
  const memory = TestBed.inject(LocalMemory);
  memory.write('look', 'dark');
  expect(memory.read('look')).toBe('dark');
  vi.restoreAllMocks();
});
