import { barPlaces, type CurveDay, curveMarks, dayOfTrade } from './overview';

const days = (...list: [string, number][]): CurveDay[] => list.map(([day, trades]) => ({ day, text: day, trades }));

describe('the axis of the chart', () => {
  it('names each month at its first trade, and the year when a new one starts', () => {
    const all = days(['2026-11-03', 2], ['2026-11-20', 5], ['2026-12-01', 6], ['2027-01-04', 9]);
    expect(curveMarks(all, 8)).toEqual([{ trade: 1, text: 'November' }, { trade: 6, text: 'December' }, { trade: 7, text: 'Jan 2027' }]);
    expect(curveMarks(all, 4).map((m) => m.text)).toEqual(['Nov', 'Dec', 'Jan 2027']);
  });
  it('leaves names out when there is no room for all of them', () => {
    const year = days(...Array.from({ length: 12 }, (_, i): [string, number] => [`2026-${String(i + 1).padStart(2, '0')}-05`, i + 1]));
    expect(curveMarks(year, 4).map((m) => m.text)).toEqual(['Jan 2026', 'Apr', 'Jul', 'Oct']);
  });
  it('names days when all trades are of one month', () => {
    expect(curveMarks(days(['2026-11-03', 2], ['2026-11-20', 5]), 8)).toEqual([{ trade: 1, text: '3 Nov' }, { trade: 3, text: '20 Nov' }]);
    expect(curveMarks([], 8)).toEqual([]);
  });
});

it('a place on the chart belongs to the day on which that trade was closed', () => {
  const all = days(['2026-11-03', 2], ['2026-11-20', 5]);
  expect([0, 2, 2.1, 5, 99].map((n) => dayOfTrade(all, n)?.day.slice(8))).toEqual(['03', '03', '20', '20', '20']);
  expect(dayOfTrade([], 1)).toBeNull();
});

it('bars start at one line of zero: gains to the right, losses to the left', () => {
  expect(barPlaces([75, -25, 0])).toEqual({ zero: 25, bars: [{ left: 25, width: 75 }, { left: 0, width: 25 }, { left: 25, width: 0 }] });
  expect(barPlaces([10, 5]).zero).toBe(0);
  expect(barPlaces([0])).toEqual({ zero: 0, bars: [{ left: 0, width: 0 }] });
});
