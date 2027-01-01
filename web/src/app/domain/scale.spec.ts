import { counted, tone } from './figures';
import { linear, ticks, timeTicks } from './scale';
import { chooseSession } from './session';
import { textParts } from './trade';
import { session } from '../../testing/examples';

it('a scale goes from a value to a place', () => {
  const y = linear([10, 20], [100, 0]);
  expect([y(10), y(15), y(20)]).toEqual([100, 50, 0]);
  expect(linear([5, 5], [0, 100])(5)).toBe(0); // One price only
});

it('the marks of an axis are round and inside the range', () => {
  expect(ticks(51.7, 53.6, 4)).toEqual([52, 52.5, 53, 53.5]);
  expect(ticks(-3.4, 11.2, 5)).toEqual([0, 5, 10]);
  expect(ticks(5, 5, 4)).toEqual([5]);
});

it('the times of an axis are full', () => {
  expect(timeTicks(585, 675, 5).map((t) => t.text)).toEqual(['10:00', '10:30', '11:00']);
  expect(timeTicks(570, 960, 5).map((t) => t.text)).toEqual(['10:00', '12:00', '14:00', '16:00']);
});

it('figures have a sign and a word', () => {
  expect([tone(1), tone(-1), tone(0), tone(null)]).toEqual(['gain', 'loss', '', '']);
  expect([counted(1), counted(1250)]).toEqual(['1 trade', '1,250 trades']);
});

it('bold parts of a text keep the spaces as they are', () => {
  expect(textParts('cost **2.3 bps**, and')).toEqual([{ text: 'cost ', strong: false }, { text: '2.3 bps', strong: true }, { text: ', and', strong: false }]);
});

it('the session of the address comes first, then the last one, then the newest', () => {
  const all = [session('new'), session('old')];
  expect([chooseSession(all, 'old', null), chooseSession(all, 'gone', 'old'), chooseSession(all, null, null), chooseSession([], 'old', 'old')].map((s) => s?.id)).toEqual(['old', 'old', 'new', undefined]);
});
