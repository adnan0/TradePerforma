const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const two = (n: number) => String(n).padStart(2, '0');

/** Nothing for a day that does not exist, for example 30 Feb. */
function makeDay(year: number, month: number, day: number): Date | null {
  const date = new Date(year, month - 1, day);
  return year >= 1900 && date.getMonth() === month - 1 && date.getDate() === day ? date : null;
}

/** Reads `11 Dec 2026`, `Dec 11, 2026`, `2026-12-11`, and `12/11/2026`, in which the month is first as on US markets. */
export function readDay(text: string): Date | null {
  const plain = text.trim();
  const iso = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(plain);
  if (iso) return makeDay(+iso[1]!, +iso[2]!, +iso[3]!);
  const us = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/.exec(plain);
  if (us) return makeDay(+us[3]!, +us[1]!, +us[2]!);
  const words = /^(\d{1,2})\.? ([a-z]{3})[a-z]*\.?,? (\d{4})$/i.exec(plain) ?? /^([a-z]{3})[a-z]*\.? (\d{1,2}),? (\d{4})$/i.exec(plain);
  if (!words) return null;
  const [day, month] = /^\d/.test(words[1]!) ? [words[1]!, words[2]!] : [words[2]!, words[1]!];
  return makeDay(+words[3]!, MONTHS.findIndex((x) => x.toLowerCase() === month.toLowerCase()) + 1, +day);
}

export const dayText = (day: Date) => `${day.getDate()} ${MONTHS[day.getMonth()]} ${day.getFullYear()}`;
export const isoDay = (day: Date) => `${day.getFullYear()}-${two(day.getMonth() + 1)}-${two(day.getDate())}`;

/** Reads `9:35`, `09:35:02`, `093502`, and `3:59 pm`. The answer has 24 hours: `09:35` or `09:35:02`. */
export function readClock(text: string): string | null {
  const found = /^(\d{1,2})[:.](\d\d)(?:[:.](\d\d))? ?([ap]m)?$/i.exec(text.trim()) ?? /^(\d\d)(\d\d)(\d\d)?$/.exec(text.trim());
  if (!found) return null;
  const [, hours, minutes, seconds, half] = found;
  let hour = +hours!;
  if (half) {
    if (hour < 1 || hour > 12) return null;
    hour = (hour % 12) + (half.toLowerCase() === 'pm' ? 12 : 0);
  }
  if (hour > 23 || +minutes! > 59 || +(seconds ?? 0) > 59) return null;
  return `${two(hour)}:${minutes}${seconds === undefined ? '' : `:${seconds}`}`;
}

/** A day and a time as one text for the API, for example `2026-12-11T09:35:02`. What is missing stays empty, and nothing at all is an empty text. */
export const joinMoment = (day: string, clock: string) => (day || clock.trim() ? `${day}T${clock.trim()}` : '');
export const splitMoment = (text: string): readonly [day: string, clock: string] => {
  const at = text.indexOf('T');
  return at < 0 ? ['', ''] : [text.slice(0, at), text.slice(at + 1)];
};

export function readMoment(text: string): string | null {
  const [day, clock] = splitMoment(text);
  const time = readClock(clock);
  return readDay(day) && time ? `${day}T${time}` : null;
}
