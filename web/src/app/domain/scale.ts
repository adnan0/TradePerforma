/** From a value to a place in a drawing. */
export type Scale = (value: number) => number;

export function linear(from: readonly [number, number], to: readonly [number, number]): Scale {
  const width = from[1] - from[0] || 1;
  return (value) => to[0] + ((value - from[0]) / width) * (to[1] - to[0]);
}

/** Round numbers for an axis, about `count` of them, all inside the range. */
export function ticks(low: number, high: number, count: number): number[] {
  if (!(high > low)) return [low];
  const rough = (high - low) / count;
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((x) => x * power).find((x) => x >= rough * 0.999) ?? rough;
  const first = Math.ceil(low / step - 1e-9);
  const last = Math.floor(high / step + 1e-9);
  return Array.from({ length: Math.max(0, last - first + 1) }, (_, i) => Number(((first + i) * step).toPrecision(12)));
}

/** Full quarters or half hours of a day, for example `10:15`. */
export function timeTicks(first: number, last: number, count: number): { readonly minute: number; readonly text: string }[] {
  const step = [5, 10, 15, 30, 60, 120, 240].find((x) => (last - first) / x <= count) ?? 240;
  const out = [];
  for (let m = Math.ceil(first / step) * step; m <= last; m += step) out.push({ minute: m, text: `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}` });
  return out;
}
