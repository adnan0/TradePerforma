import type { ProviderToken } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { content, fakes, fileCheck, fixCheck, newFindings, provideFakes, rejected } from '../../testing/examples';
import { FileImportStore, FixImportStore, ImportResultStore } from './import.store';
import { Problem } from './problem';
import { SessionStore } from './session.store';

let f: ReturnType<typeof fakes>;
beforeEach(() => {
  f = fakes();
  TestBed.configureTestingModule({ providers: [...provideFakes(f), ImportResultStore, FileImportStore, FixImportStore] });
});
const settle = async () => {
  for (let i = 0; i < 6; i++) {
    TestBed.tick();
    await new Promise((done) => setTimeout(done));
  }
};
const file = (name = 'fills.csv', text = 'x') => new File([text], name);
const start = async <T>(type: ProviderToken<T>) => {
  TestBed.inject(SessionStore);
  await settle();
  return TestBed.inject(type);
};
const lastRules = () => f.imports.check.mock.lastCall![2];

describe('a file with trades', () => {
  const open = async (name?: string) => {
    const store = await start(FileImportStore);
    store.choose(file(name));
    await settle();
    return store;
  };

  it('is checked with the suggested columns at once, and nothing is stored', async () => {
    const store = await open();
    expect(lastRules()).toEqual({ profile: 'EXECUTION', mapping: { symbol: 'ticker', side: 'action', quantity: 'qty', price: 'price', executed_at: 'time' }, timeZone: null, dateFormat: null, sellMayOpenShort: false });
    expect([store.check()?.accepted, store.canImport(), f.imports.save.mock.calls.length]).toEqual([2, true, 0]);
  });

  it('every choice is checked, and the same one is not checked twice', async () => {
    const store = await open();
    store.timeZone.set('UTC');
    await settle();
    store.timeZone.set('UTC');
    store.dateFormat.set('  ');
    await settle();
    expect([f.imports.check.mock.calls.length, lastRules().timeZone]).toEqual([2, 'UTC']);
    store.chooseColumn('fees', 'note');
    await settle();
    expect(lastRules().mapping['fees']).toBe('note');
  });

  it('is not checked while a required column is missing', async () => {
    const store = await open();
    store.chooseColumn('side', null);
    await settle();
    const missing = store.missing().map((x) => x.label);
    expect([f.imports.check.mock.calls.length, missing, store.check(), store.canImport()]).toEqual([1, ['Side'], null, false]);
  });

  it('another kind of row brings other fields, and the time zone stays', async () => {
    const store = await open();
    store.timeZone.set('UTC');
    f.imports.read.mockResolvedValue(content({ profile: 'ROUND_TRIP' }));
    store.chooseKind('ROUND_TRIP');
    await settle();
    expect([f.imports.read.mock.lastCall?.slice(2, 3), lastRules().profile, lastRules().timeZone]).toEqual([['ROUND_TRIP'], 'ROUND_TRIP', 'UTC']);
  });

  it('another file starts from the beginning', async () => {
    const store = await open('demo_fills.csv');
    expect(store.isDemo()).toBe(true);
    store.timeZone.set('UTC');
    store.sellMayOpenShort.set(true);
    store.chooseKind('ROUND_TRIP');
    store.choose(file('other.csv'));
    await settle();
    expect([store.isDemo(), store.timeZone(), store.sellMayOpenShort(), f.imports.read.mock.lastCall?.[2]]).toEqual([false, null, false, null]);
  });

  it('a file that is too large or empty is refused, and the one before stays', async () => {
    const store = await open();
    store.choose(file('empty.csv', ''));
    expect([store.refused(), store.file()?.name]).toEqual(['empty.csv is empty.', 'fills.csv']);
  });

  it('the time zone is asked for when the times have none', async () => {
    f.imports.check.mockResolvedValue(fileCheck({ accepted: 0, rejectedRows: [rejected(2, 'AMBIGUOUS_TIME')] }));
    const store = await open();
    expect(store.needsTimeZone()).toBe(true);
    // Until the next answer is there, the old counts are not shown as if they belonged to the new choice
    let answer!: (check: ReturnType<typeof fileCheck>) => void;
    f.imports.check.mockReturnValue(new Promise((done) => (answer = done)));
    store.timeZone.set('UTC');
    await settle();
    expect([store.needsTimeZone(), store.canImport()]).toEqual([true, false]);
    answer(fileCheck());
    await settle();
    expect([store.needsTimeZone(), store.canImport()]).toEqual([false, true]);
  });

  it('is stored with the decisions, and only once', async () => {
    f.imports.check.mockResolvedValue(fileCheck({ accepted: 1, candidates: [4, 5], isRepeat: true }));
    const store = await open();
    expect(store.canImport()).toBe(false);
    store.confirmRepeat.set(true);
    store.kept.set([5]);
    await Promise.all([store.save(), store.save()]);
    expect(f.imports.save.mock.calls).toHaveLength(1);
    expect(f.imports.save.mock.lastCall![3]).toEqual({ acceptRows: [5], confirmRepeat: true, isDemo: false });
    expect(TestBed.inject(ImportResultStore).done()).toEqual({ id: 'i9', file: 'fills.csv', text: 'Imported 2 rows. 4 were rejected and 1 was a duplicate.' });
    expect(store.file()).toBeNull();
  });

  it('a file that arrived in another window meanwhile is checked again, so that the question appears', async () => {
    const store = await open();
    f.imports.save.mockRejectedValueOnce(new Problem('REPEAT_IMPORT', 'This file was imported before.'));
    f.imports.check.mockResolvedValue(fileCheck({ isRepeat: true }));
    await store.save();
    await settle();
    expect([store.saveProblem()?.message, store.check()?.isRepeat, store.canImport(), store.file()?.name]).toEqual(['This file was imported before.', true, false, 'fills.csv']);
  });

  it('another session checks the file again, because it can have other trades', async () => {
    const store = await open();
    TestBed.inject(SessionStore).choose('s2');
    await settle();
    expect([f.imports.check.mock.lastCall?.[0], store.file()?.name]).toEqual(['s2', 'fills.csv']);
  });

  it('the rejected rows are saved as a file that no spreadsheet can run', async () => {
    const store = await open();
    store.saveRejected();
    expect(f.download.files).toEqual([['rejected_rows.csv', "Row,Field,Value,Reason,Code\r\n6,Quantity,'=-5,Quantity must be greater than 0.,INVALID_VALUE\r\n"]]);
  });

  it('a file that cannot be read is a problem, and it can be tried again', async () => {
    f.imports.read.mockRejectedValueOnce(new Problem('IMPORT_REJECTED', 'The file has no rows.'));
    const store = await open();
    expect([store.problem()?.message, store.canImport()]).toEqual(['The file has no rows.', false]);
    store.tryAgain();
    await settle();
    expect([store.problem(), store.canImport()]).toEqual([null, true]);
  });
});

describe('a FIX log', () => {
  it('can be pasted', async () => {
    const store = await start(FixImportStore);
    store.paste('   ');
    expect(store.file()).toBeNull();
    store.paste('8=FIX.4.4|');
    await settle();
    expect([store.file()?.name, store.check()?.valid, store.isDemo()]).toEqual(['pasted.fix', 2, false]);
    await store.save();
    expect(TestBed.inject(ImportResultStore).done()).toEqual({ id: 'i9', file: 'The pasted log', text: 'Stored 1,442 messages and 2 fills.' });
  });

  it('a log without messages, or one that was imported before, is not stored just so', async () => {
    f.imports.checkFix.mockResolvedValueOnce(fixCheck({ messages: 0 })).mockResolvedValue(fixCheck({ isRepeat: true }));
    const store = await start(FixImportStore);
    store.choose(file('a.log'));
    await settle();
    expect(store.canImport()).toBe(false);
    store.choose(file('b.log'));
    await settle();
    expect(store.canImport()).toBe(false);
    store.confirmRepeat.set(true);
    expect(store.canImport()).toBe(true);
  });
});

describe('after an import', () => {
  it('the new trades are checked, and the blotter is read again', async () => {
    const store = await start(FileImportStore);
    const result = TestBed.inject(ImportResultStore);
    store.choose(file());
    await settle();
    const before = f.trades.blotter.mock.calls.length;
    await store.save();
    await settle();
    expect([result.findings(), f.trades.blotter.mock.calls.length, f.imports.findings.mock.lastCall?.slice(0, 2)]).toEqual([newFindings(), before + 1, ['s1', 'i9']]);
    result.openTrade('b');
    expect([f.address.opened.at(-1)?.page, f.address.place().trade]).toEqual(['/blotter', 'b']);
    TestBed.inject(SessionStore).choose('s2');
    await settle();
    expect(result.done()).toBeNull();
  });
});
