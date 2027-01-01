import { TestBed } from '@angular/core/testing';

import { draft, fakes, order, provideFakes, row } from '../../testing/examples';
import { BlotterStore } from './blotter.store';
import { LookStore } from './look.store';
import { Problem } from './problem';
import { SessionStore } from './session.store';
import { TicketStore } from './ticket.store';

let f: ReturnType<typeof fakes>;
beforeEach(() => {
  f = fakes();
  TestBed.configureTestingModule({ providers: [...provideFakes(f), TicketStore] });
});
const settle = async () => {
  for (let i = 0; i < 4; i++) {
    TestBed.tick();
    await new Promise((done) => setTimeout(done));
  }
};
const start = async () => {
  const session = TestBed.inject(SessionStore);
  await settle();
  return session;
};

describe('sessions', () => {
  it('the open one stands in the address and is remembered', async () => {
    const session = await start();
    expect([session.currentId(), f.address.place().session, f.memory.kept.get('last-session')]).toEqual(['s1', 's1', 's1']);
    session.choose('s2');
    await settle();
    expect([session.current()?.name, f.memory.kept.get('last-session')]).toEqual(['Session s2', 's2']);
  });

  it('the address decides after a reload, and a session that is gone is replaced', async () => {
    f.address.change({ session: 's2', run: 'r1' });
    const session = await start();
    expect([session.currentId(), session.run()?.id]).toEqual(['s2', 'r1']);
    await session.delete('s2');
    await settle();
    expect([session.currentId(), f.address.place()]).toEqual(['s1', { session: 's1', run: null, trade: null, tab: null, view: null }]);
  });

  it('a new one is opened, and the newest analysis is shown', async () => {
    const session = await start();
    await session.create('Q1', true);
    await settle();
    expect([session.current()?.name, session.current()?.isPractice, session.run()?.id]).toEqual(['Q1', true, 'r2']);
  });

  it('a database that does not answer is one plain problem, and it can be tried again', async () => {
    f.sessions.list.mockRejectedValueOnce(new Problem('DATABASE_UNAVAILABLE', 'The database does not answer.'));
    const session = await start();
    expect(session.problem()?.message).toBe('The database does not answer.');
    session.tryAgain();
    await settle();
    expect([session.problem(), session.currentId()]).toEqual([null, 's1']);
  });
});

describe('the blotter', () => {
  const blotter = async () => {
    await start();
    const store = TestBed.inject(BlotterStore);
    await settle();
    return store;
  };

  it('filters, sorts, and starts at the first page again', async () => {
    f.trades.blotter.mockResolvedValue({ pnlLabel: 'Net P&L', rows: Array.from({ length: 120 }, (_, i) => row({ key: `k${i}`, symbol: i < 60 ? 'AAA' : 'BBB' })), hasDemo: false, problem: null });
    const store = await blotter();
    store.page.set(2);
    expect(store.shown()).toHaveLength(20);
    store.search('bb');
    expect([store.page(), store.found().length, store.shown().length]).toEqual([0, 60, 50]);
  });

  it('keeps ticked trades while other rows are shown, and ticks all that the filters let through', async () => {
    const store = await blotter();
    store.tick('b');
    store.showGroup('open');
    expect([store.selected().map((r) => r.key), store.canAnalyse(), store.someTicked()]).toEqual([['b'], true, false]);
    store.tickAll();
    expect(store.selected().map((r) => r.key)).toEqual(['b', 'c']);
    store.showGroup('all');
    store.tickAll();
    expect([store.selected().map((r) => r.key), store.allTicked()]).toEqual([['a', 'b', 'c'], true]); // `d` closes nothing and cannot be analysed
  });

  it('analyses the ticked trades and opens the result', async () => {
    const store = await blotter();
    store.tick('a');
    await store.analyse();
    expect([f.trades.analyse.mock.calls, f.address.opened[0]?.page, f.address.place().run, store.selected()]).toEqual([[['s1', ['a']]], '/performance', 'r3', []]);
  });

  it('opens a trade through the address, and loads it again after it was changed', async () => {
    const store = await blotter();
    store.open('b');
    await settle();
    expect([f.address.place().trade, store.trade()?.row.symbol, store.records()?.length]).toEqual(['b', 'MSFT', 1]);
    store.search('zzz');
    store.showSaved('b');
    expect(f.address.opened.at(-1)?.page).toBe('/blotter');
    await settle();
    expect([store.isFiltered(), f.trades.trade.mock.calls.length, f.trades.blotter.mock.calls.length]).toEqual([false, 2, 2]);
  });

  it('closes the trade after its ticket was deleted, and keeps it when that did not work', async () => {
    const store = await blotter();
    store.open('b');
    f.tickets.delete.mockRejectedValueOnce(new Problem('X', 'No'));
    await expect(store.deleteTicket('t')).rejects.toThrow('No');
    expect(store.openKey()).toBe('b');
    await store.deleteTicket('t');
    expect([store.openKey(), f.tickets.delete.mock.calls.at(-1)]).toEqual([null, ['s1', 't']]);
  });

  it('remembers the columns, and starts without filters in another session', async () => {
    const store = await blotter();
    store.toggleColumn('broker');
    store.toggleColumn('status');
    expect(f.memory.kept.get('blotter-columns')).toBe('quantity,opened,closed,entry,exit,pnl,findings,strategy,status');
    store.search('a');
    store.tick('a');
    TestBed.inject(SessionStore).choose('s2');
    await settle();
    expect([store.isFiltered(), store.selected()]).toEqual([false, []]);
  });

  it('saves the trades that are shown', async () => {
    const store = await blotter();
    store.search('msft');
    store.saveCsv();
    expect([f.download.files[0]?.[0], f.download.files[0]?.[1].split('\r\n').length]).toEqual(['blotter.csv', 3]);
  });
});

describe('a ticket', () => {
  const ticket = async () => {
    await start();
    return TestBed.inject(TicketStore);
  };

  it('is checked when its entries change, and only then', async () => {
    const store = await ticket();
    store.change(draft());
    await settle();
    store.change(draft({ symbol: ' NVDA ' }));
    await settle();
    expect([f.tickets.check.mock.calls.length, store.problems(), store.check()?.messages.length]).toEqual([1, [], 1]);
  });

  it('is saved as it stands now, with the same reference every time', async () => {
    const store = await ticket();
    store.change(draft());
    await store.save(draft({ quantity: '5' }));
    await store.save(draft({ quantity: '6' }));
    const sent = f.tickets.save.mock.calls as unknown as [string, { quantity: string; reference: string }, boolean][];
    expect(sent.map(([session, entry, repeat]) => [session, entry.quantity, repeat])).toEqual([['s1', '5', false], ['s1', '6', false]]);
    expect(new Set(sent.map(([, entry]) => entry.reference)).size).toBe(1);
  });

  it('is not saved while an entry cannot be read, also when the API does not need it', async () => {
    const store = await ticket();
    expect(await store.save(draft({ entry: order({ fees: 'free' }) }))).toBeNull();
    expect([f.tickets.save.mock.calls.length, store.problems()]).toEqual([0, ['Fees must be a number, for example 125.80']]);
  });

  it('is not saved while the API finds a problem', async () => {
    f.tickets.check.mockResolvedValue({ problems: ['Symbol is missing'], messages: [] });
    const store = await ticket();
    store.change(draft({ symbol: '' }));
    await settle();
    expect([await store.save(draft({ symbol: '' })), f.tickets.save.mock.calls.length]).toEqual([null, 0]);
  });

  it('asks before it stores a fill that is there already, and asks again when the entries change', async () => {
    const store = await ticket();
    f.tickets.save.mockRejectedValueOnce(new Problem('REPEAT_IMPORT', 'There already'));
    expect([await store.save(draft()), store.isRepeat(), store.saveProblem()]).toEqual([null, true, null]);
    store.isSeparate.set(true);
    store.change(draft({ quantity: '7' }));
    expect([store.isRepeat(), store.isSeparate()]).toEqual([false, false]);
    store.isSeparate.set(true);
    expect([await store.save(draft({ quantity: '7' })), (f.tickets.save.mock.calls.at(-1) as unknown[])[2]]).toEqual(['new-trade', true]);
  });

  it('says why it was not saved', async () => {
    const store = await ticket();
    f.tickets.save.mockRejectedValueOnce(new Problem('UNSUPPORTED_FORMAT', 'This execution ID is there already.'));
    expect([await store.save(draft()), store.saveProblem()?.message, store.isSaving()]).toEqual([null, 'This execution ID is there already.', false]);
  });
});

it('the look is kept', () => {
  TestBed.inject(LookStore).choose('dark');
  expect([...f.memory.kept.values()]).toEqual(['dark']);
});
