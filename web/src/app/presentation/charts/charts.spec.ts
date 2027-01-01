import { TestBed } from '@angular/core/testing';

import { figure, performance, results, trade } from '../../../testing/examples';
import { provideIcons } from '../parts/icons';
import { GroupBars } from './group-bars';
import { PnlCurveChart } from './pnl-curve';
import { PriceChart } from './price-chart';
import { ScoreStrip } from './score-strip';
import { SlippageRange } from './slippage-range';

const analysis = trade().analysis!;
beforeEach(() => TestBed.configureTestingModule({ providers: [provideIcons()] }));

describe('the price of the day', () => {
  const show = (fills = analysis.charts[0]!.fills) => {
    const made = TestBed.createComponent(PriceChart);
    made.componentRef.setInput('day', { ...analysis.charts[0]!, fills });
    made.detectChanges();
    return made;
  };
  const marks = (svg: Element) => [...svg.querySelectorAll('path[fill="var(--ink)"]')].map((p) => p.getAttribute('d')!);

  it('names the entry and the exit, and says everything in words too', () => {
    const svg = show().nativeElement.querySelector('svg') as SVGElement;
    expect(svg.textContent).toContain('Entry 10:00');
    expect(svg.textContent).toContain('Exit 10:30');
    expect(svg.getAttribute('aria-label')).toBe('Price from 10:00 to 10:30, between $49.90 and $53.20. Entry: Sell 100 at $50.00, 10:00:05. Exit: Buy 100 at $53.00, 10:30:10.');
  });

  it('points up for a purchase and down for a sale', () => {
    const [sale, purchase] = marks(show().nativeElement as Element);
    expect([sale!.endsWith('l7-12h-14z'), purchase!.endsWith('l7 12h-14z')]).toEqual([true, true]);
  });

  it('keeps every name inside the drawing and has no broken number', () => {
    const made = show();
    const html = (made.nativeElement as Element).innerHTML;
    expect(html).not.toMatch(/NaN|Infinity/);
    for (const text of (made.nativeElement as Element).querySelectorAll('text[font-weight]')) expect(+text.getAttribute('x')!).toBeGreaterThanOrEqual(34);
  });

  it('also works with a single price', () => {
    const made = TestBed.createComponent(PriceChart);
    made.componentRef.setInput('day', { day: '2026-12-10', points: [{ minute: 600, time: '10:00', close: 5, high: 5, low: 5 }], fills: [] });
    made.detectChanges();
    expect((made.nativeElement as Element).innerHTML).not.toMatch(/NaN|Infinity/);
  });
});

it('the slippage stands outside its normal range when it is above normal', () => {
  const made = TestBed.createComponent(SlippageRange);
  made.componentRef.setInput('slippage', analysis.slippage);
  made.detectChanges();
  const at = (selector: string) => parseFloat((made.nativeElement as Element).querySelector<HTMLElement>(selector)!.style.left);
  const range = (made.nativeElement as Element).querySelector<HTMLElement>('.bg-plum-line')!;
  expect(at('.bg-loss-mark')).toBeGreaterThan(parseFloat(range.style.left) + parseFloat(range.style.width));
  expect((made.nativeElement as Element).querySelector('[role=img]')!.getAttribute('aria-label')).toBe('Slippage 9 bps. Expected cost 2 bps. Normal range from −3 bps to 5 bps.');
});

it('a score that was not calculated has no dot, but a reason', () => {
  const made = TestBed.createComponent(ScoreStrip);
  made.componentRef.setInput('score', { label: 'Exit timing', value: figure(null, 'N/A'), note: 'The trade is open', meaning: '', signed: false });
  made.detectChanges();
  const place = made.nativeElement as Element;
  expect([place.querySelector('.bg-series'), place.textContent.includes('N/A'), place.textContent.includes('The trade is open')]).toEqual([null, true, true]);
});

describe('the cumulative P&L', () => {
  const show = (curve = results().curve) => {
    const made = TestBed.createComponent(PnlCurveChart);
    made.componentRef.setInput('curve', curve);
    made.detectChanges();
    return made;
  };
  const svg = (made: ReturnType<typeof show>) => (made.nativeElement as Element).querySelector('svg')!;

  it('starts at zero, has one point for each closed trade, and says everything in words too', () => {
    const drawing = svg(show());
    const [area, line] = [...drawing.querySelectorAll('path')].map((p) => p.getAttribute('d')!);
    expect([line!.split('L').length, area!.endsWith('Z'), drawing.getAttribute('aria-label')]).toEqual([5, true, 'Cumulative net P&L of 4 closed trades.']);
    expect(drawing.textContent).toContain('$80.00 on 1 Sep');
    expect(drawing.innerHTML).not.toMatch(/NaN|Infinity/);
  });

  it('shows the day below the mouse, and nothing when the mouse has left', () => {
    const made = show();
    const drawing = svg(made);
    vi.spyOn(drawing, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 760, 268));
    const at = (x: number) => {
      drawing.dispatchEvent(new PointerEvent('pointermove', { clientX: x }));
      made.detectChanges();
      return drawing.querySelector('.under')?.textContent;
    };
    expect([at(0), at(300), at(760)]).toEqual(['31 Aug, −$20.00', '1 Sep, $30.00', '2 Oct, $60.00']);
    drawing.dispatchEvent(new PointerEvent('pointerleave'));
    made.detectChanges();
    expect(drawing.querySelector('.under')).toBeNull();
  });

  it('also works without a trade, and with losses only', () => {
    expect(svg(show({ totals: [], days: [], mark: null, words: 'No closed trade.' })).innerHTML).not.toMatch(/NaN|Infinity/);
    expect(svg(show({ totals: [-5], days: [{ day: '2026-08-31', text: '31 Aug, −$5.00', trades: 1 }], mark: null, words: 'x' })).innerHTML).not.toMatch(/NaN|Infinity/);
  });
});

it('the drawdown names its lowest point, has no months, and shows the day that another chart shows', () => {
  const made = TestBed.createComponent(PnlCurveChart);
  for (const [name, value] of Object.entries({ curve: performance().drawdown, isDrawdown: true, pointer: 300 })) made.componentRef.setInput(name, value);
  made.detectChanges();
  const drawing = (made.nativeElement as Element).querySelector('svg')!;
  expect([drawing.querySelector('.under')?.textContent, drawing.textContent.includes('September')]).toEqual(['1 Sep, $30.00', false]);
  made.componentRef.setInput('pointer', null);
  made.detectChanges();
  expect([drawing.textContent.includes('−$50.00 on 1 Sep'), drawing.querySelectorAll('circle').length]).toEqual([true, 1]);
});

it('the bars of the strategies have their amounts beside them', () => {
  const made = TestBed.createComponent(GroupBars);
  made.componentRef.setInput('groups', results().strategies);
  made.detectChanges();
  const place = made.nativeElement as Element;
  expect(place.textContent.replace(/\s+/g, ' ')).toMatch(/ORB-1.*\+\$90\.00.*2 trades.*MR-2.*−\$30\.00.*2 trades/);
  expect([...place.querySelectorAll<HTMLElement>('[style*=width]')].map((b) => [parseFloat(b.style.left), parseFloat(b.style.width)])).toEqual([[25, 75], [0, 25]]);
});
