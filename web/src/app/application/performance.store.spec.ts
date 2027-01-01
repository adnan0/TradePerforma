import { TestBed } from '@angular/core/testing';

import { analysisChoices, fakes, performance, provideFakes } from '../../testing/examples';
import { selectionOf } from '../domain/performance';
import { AnalysisStore } from './analysis.store';
import { PerformanceStore } from './performance.store';
import { Problem } from './problem';
import { SessionStore } from './session.store';

let f: ReturnType<typeof fakes>;
beforeEach(() => {
  f = fakes();
  TestBed.configureTestingModule({ providers: [...provideFakes(f), PerformanceStore, AnalysisStore] });
});
const settle = async () => {
  for (let i = 0; i < 5; i++) {
    TestBed.tick();
    await new Promise((done) => setTimeout(done));
  }
};
const asked = () => f.performance.performance.mock.calls.map(([session, run]) => [session, run]);

describe('the analysis on the page', () => {
  const start = async () => {
    const store = TestBed.inject(PerformanceStore);
    await settle();
    return store;
  };

  it('is that of the address, otherwise the newest, also when the address names one that is gone', async () => {
    const store = await start();
    expect([asked().at(-1), store.performance()?.runId]).toEqual([['s1', 'r2'], 'r2']);
    TestBed.inject(SessionStore).chooseRun('r1');
    await settle();
    expect(asked().at(-1)).toEqual(['s1', 'r1']);
    f.address.change({ run: 'gone' });
    await settle();
    expect(asked().at(-1)).toEqual(['s1', 'r2']);
  });

  it('a new one is not asked for twice, and the list without it does not bring back an old one', async () => {
    await start();
    const session = TestBed.inject(SessionStore);
    f.sessions.runs.mockResolvedValue([{ id: 'r3', startedAt: { at: '', text: '', full: '' }, label: 'New' }]);
    f.performance.performance.mockClear();
    session.reloadRuns();
    f.address.open('/performance', { run: 'r3' });
    await settle();
    expect(asked()).toEqual([['s1', 'r3']]);
  });

  it('its tab and its choice stand in the address, and another tab starts without a choice', async () => {
    const store = await start();
    expect(store.tab()).toBe('curve');
    store.showTab('breakdown');
    store.show('broker');
    expect([store.tab(), store.view(), f.address.place().tab]).toEqual(['breakdown', 'broker', 'breakdown']);
    store.showTab('findings');
    expect([store.tab(), store.view()]).toEqual(['findings', null]);
    f.address.change({ tab: 'nonsense' });
    expect(store.tab()).toBe('curve');
  });

  it('only open trades: the first tab is the one with the findings', async () => {
    f.performance.performance.mockResolvedValue(performance({ curve: null }));
    const store = await start();
    expect([store.tabs().length, store.tab()]).toEqual([3, 'findings']);
  });

  it('no analysis asks for nothing, and a problem can be tried again', async () => {
    f.sessions.runs.mockResolvedValue([]);
    const store = await start();
    expect([asked(), store.performance(), store.isLoading()]).toEqual([[], null, false]);
    f.sessions.runs.mockResolvedValue([{ id: 'r1', startedAt: { at: '', text: '', full: '' }, label: '' }]);
    f.performance.performance.mockRejectedValueOnce(new Problem('DATABASE_UNAVAILABLE', 'The database does not answer.'));
    TestBed.inject(SessionStore).reloadRuns();
    await settle();
    expect(store.problem()?.message).toBe('The database does not answer.');
    store.reload();
    await settle();
    expect([store.problem(), store.performance()?.runId]).toEqual([null, 'r2']);
  });
});

describe('a new analysis', () => {
  const choices = analysisChoices();
  const selection = selectionOf({ sources: ['f1'], symbols: [], strategies: [], brokers: [], start: null, end: null, startingEquity: null, lossLimit: null }, choices);
  const start = async () => {
    const store = TestBed.inject(AnalysisStore);
    await settle();
    return store;
  };

  it('counts the trades once for each selection. Amounts do not change them', async () => {
    const store = await start();
    expect([store.choices()?.symbols.length, store.match()]).toEqual([3, null]);
    store.change(selection);
    await settle();
    store.change({ ...selection, lossLimit: '250', startingEquity: '100000' });
    await settle();
    expect([store.match()?.trades, f.performance.check.mock.calls.length]).toEqual([5, 1]);
    store.change({ ...selection, symbols: ['AMD'] });
    await settle();
    expect(f.performance.check.mock.calls.at(-1)![1].symbols).toEqual(['AMD']);
  });

  it('is stored with everything that was chosen, and opened', async () => {
    const store = await start();
    f.address.change({ tab: 'data' });
    expect(await store.start({ ...selection, lossLimit: '250' })).toBe(true);
    expect(f.performance.start).toHaveBeenCalledWith('s1', { ...selection, lossLimit: '250' });
    expect([f.address.opened.at(-1)?.page, f.address.place().run, f.address.place().tab, store.isRunning()]).toEqual(['/performance', 'r3', null, false]);
  });

  it('a start that did not work says why, until something else is chosen', async () => {
    const store = await start();
    f.performance.start.mockRejectedValueOnce(new Problem('INVALID_ENTRY', 'No closed trade matches this selection.'));
    expect(await store.start(selection)).toBe(false);
    expect([store.problem()?.message, store.isRunning(), f.address.opened]).toEqual(['No closed trade matches this selection.', false, []]);
    store.change({ ...selection, symbols: ['AMD'] });
    expect(store.problem()).toBeNull();
  });
});
