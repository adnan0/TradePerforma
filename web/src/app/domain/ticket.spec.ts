import { draft, order, settingsOf } from '../../testing/examples';
import { allProblems, newReference, readAmount, sameName, toEntry, unreadable } from './ticket';

const entry = (more = {}) => toEntry(draft(more), 'TP1', settingsOf);

describe('an amount', () => {
  it.each([['1,250.50', '1250.50'], ['$125.8', '125.8'], ['.5', '0.5'], ['100.', '100'], ['0', '0']])('reads %s as %s', (text, amount) => expect(readAmount(text)).toBe(amount));
  it.each(['', 'abc', '-5', '1e5', '1.2.3', '12345678901', '0.123456789'])('does not read %j', (text) => expect(readAmount(text)).toBeNull());
});

describe('a ticket for the API', () => {
  it('keeps every digit and leaves out what was not given', () => {
    const { quantity, entry: leg, exit, plannedStop } = entry();
    expect([quantity, leg.price, leg.filledAt, leg.fees, leg.orderTime, exit, plannedStop]).toEqual(['1000', '125.7637', '2026-12-11T10:42:05', null, null, null, null]);
  });

  it('sends a price only for the order type that has it', () => {
    const prices = (orderType: '1' | '2' | '3' | '4') => {
      const leg = entry({ entry: order({ orderType, limitPrice: '126', stopPrice: '124' }) }).entry;
      return [leg.limitPrice, leg.stopPrice];
    };
    expect([prices('1'), prices('2'), prices('3'), prices('4')]).toEqual([[null, null], ['126', null], [null, '124'], ['126', '124']]);
  });

  it('sends the settings of the chosen algorithm only', () => {
    const settings = { StartTime: '9:35', MaxPercent: '10', DisplaySize: '500', Style: 'Urgent' };
    expect(entry({ entry: order({ algorithm: '1', settings }) }).entry.settings).toEqual({ StartTime: '09:35', MaxPercent: '10' });
    expect(entry({ entry: order({ algorithm: '1004', settings }) }).entry.settings).toEqual({ DisplaySize: '500', Style: 'Urgent' });
    expect(entry({ entry: order({ settings }) }).entry.settings).toEqual({});
  });

  it('has no plan and no closing order for a sell', () => {
    const sell = entry({ side: 'SELL', exit: order(), plannedStop: '1', plannedTarget: '2' });
    expect([sell.exit, sell.plannedStop, sell.plannedTarget]).toEqual([null, null, null]);
  });
});

describe('entries that cannot be read', () => {
  it('are reported, also when they are optional', () => {
    const wrong = draft({ quantity: 'ten', plannedStop: 'x', entry: order({ fees: 'free', orderTime: 'T09:35', algorithm: '1', settings: { StartTime: '25:00', MaxPercent: 'all' } }), exit: order({ price: '?' }) });
    expect(unreadable(wrong, settingsOf).map((x) => x.field)).toEqual(['Quantity', 'Start time', 'Max % of volume', 'Order time', 'Fees', 'Closing order: Fill price', 'Planned stop']);
  });

  it('do not count while their field is hidden', () => {
    const hidden = draft({ entry: order({ orderType: '1', limitPrice: 'x', stopPrice: 'x', algorithm: null, settings: { StartTime: 'x' } }) });
    expect(unreadable(hidden, settingsOf)).toEqual([]);
  });

  it('name each field once together with the problems of the API', () => {
    const own = [{ field: 'Fill price', problem: 'Fill price must be a number' }];
    expect(allProblems(own, ['Fill price is missing', 'Symbol is missing', 'Closing order: Fill price is missing'])).toEqual([
      'Fill price must be a number', 'Symbol is missing', 'Closing order: Fill price is missing',
    ]);
  });
});

it('a reference has the form that the API takes', () => expect(newReference(new Uint8Array([1, 35, 69, 103, 137, 171]))).toBe('TP0123456789AB'));

it('a name that differs only in capital letters is pointed out', () => {
  expect(sameName('demobroker a', ['DemoBroker A'])).toBe('DemoBroker A');
  expect([sameName('DemoBroker A', ['DemoBroker A']), sameName('', ['x']), sameName('new', ['x'])]).toEqual([null, null, null]);
});
