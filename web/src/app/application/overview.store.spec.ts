import { TestBed } from '@angular/core/testing';

import { fakes, overview, provideFakes } from '../../testing/examples';
import { BlotterStore } from './blotter.store';
import { OverviewStore } from './overview.store';
import { Problem } from './problem';

let f: ReturnType<typeof fakes>;
beforeEach(() => {
  f = fakes();
  TestBed.configureTestingModule({ providers: [...provideFakes(f), OverviewStore] });
});
const settle = async () => {
  for (let i = 0; i < 6; i++) {
    TestBed.tick();
    await new Promise((done) => setTimeout(done));
  }
};
const start = async () => {
  const store = TestBed.inject(OverviewStore);
  await settle();
  return store;
};

it('is asked for once, although the address gets its session meanwhile', async () => {
  const store = await start();
  expect([f.overview.overview.mock.calls.length, store.results()?.runId]).toEqual([1, 'r2']);
  f.address.change({ trade: 'x' });
  await settle();
  expect(f.overview.overview).toHaveBeenCalledTimes(1);
});

it('another analysis replaces the results without an empty page between them, but another session does not show the old ones', async () => {
  const store = await start();
  expect(store.results()?.runId).toBe('r2');
  f.overview.overview.mockReturnValue(new Promise(() => undefined));
  store.open('r1');
  await settle();
  expect([f.overview.overview.mock.lastCall?.slice(0, 2), store.results()?.runId, store.isLoading()]).toEqual([['s1', 'r1'], 'r2', true]);
  f.address.change({ session: 's2', run: null });
  await settle();
  expect(store.overview()).toBeNull();
});

it('an analysis of all trades is stored, opened, and found in the list', async () => {
  const store = await start();
  f.overview.overview.mockResolvedValue(overview({ nextStep: 'analysis', results: null }));
  const runs = f.sessions.runs.mock.calls.length;
  await TestBed.inject(BlotterStore).analyseAll();
  await settle();
  expect([f.trades.analyse.mock.lastCall, f.address.opened.at(-1)?.page, f.address.place().run, f.overview.overview.mock.lastCall?.[1]]).toEqual([['s1', 'all'], '/overview', 'r3', 'r3']);
  expect([f.sessions.runs.mock.calls.length, store.overview()?.nextStep]).toEqual([runs + 1, 'analysis']);
});

it('a problem can be tried again', async () => {
  f.overview.overview.mockRejectedValueOnce(new Problem('DATABASE_UNAVAILABLE', 'The database does not answer.'));
  const store = await start();
  expect(store.problem()?.message).toBe('The database does not answer.');
  store.reload();
  await settle();
  expect([store.problem(), store.results()?.runId]).toEqual([null, 'r2']);
});
