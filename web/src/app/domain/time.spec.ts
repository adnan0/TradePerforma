import { dayText, isoDay, joinMoment, readClock, readDay, readMoment, splitMoment } from './time';

describe('a day', () => {
  it.each(['11 Dec 2026', '11 December 2026', 'Dec 11, 2026', '2026-12-11', '12/11/2026', ' 11 dec 2026 '])('is read from %s', (text) => {
    const day = readDay(text)!;
    expect([isoDay(day), dayText(day)]).toEqual(['2026-12-11', '11 Dec 2026']);
  });
  it.each(['', '31 Feb 2026', '13/11/2026', '11 Dec', '11.12.2026', 'yesterday', '2026-02-30', '1 Foo 2026'])('is not read from %j', (text) => expect(readDay(text)).toBeNull());
});

describe('a time', () => {
  it.each([
    ['9:35', '09:35'], ['09:35:02', '09:35:02'], ['093502', '09:35:02'], ['0935', '09:35'], ['3:59 pm', '15:59'], ['12:05am', '00:05'], ['12:05 PM', '12:05'], ['9.35', '09:35'],
  ])('reads %s as %s', (text, clock) => expect(readClock(text)).toBe(clock));
  it.each(['', '24:00', '9:60', '9:35:60', '13:00 pm', '935', 'noon', '9'])('does not read %j', (text) => expect(readClock(text)).toBeNull());
});

describe('a day with its time', () => {
  it('is one text', () => {
    expect(joinMoment('2026-12-11', ' 9:35 ')).toBe('2026-12-11T9:35');
    expect(readMoment('2026-12-11T9:35')).toBe('2026-12-11T09:35');
    expect(splitMoment('2026-12-11T09:35:02')).toEqual(['2026-12-11', '09:35:02']);
  });
  it('is empty only when both are empty', () => {
    expect(joinMoment('', ' ')).toBe('');
    for (const half of [joinMoment('2026-12-11', ''), joinMoment('', '09:35'), joinMoment('?', '09:35')]) expect([half === '', readMoment(half)]).toEqual([false, null]);
  });
});
