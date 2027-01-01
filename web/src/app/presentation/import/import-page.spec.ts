import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { content, fakes, fileCheck, fixCheck, newFindings, provideFakes, rejected, wordsOf } from '../../../testing/examples';
import { Problem } from '../../application/problem';
import { provideIcons } from '../parts/icons';
import { ImportPage } from './import-page';

let f: ReturnType<typeof fakes>;
let made: ComponentFixture<ImportPage>;
const page = () => made.nativeElement as HTMLElement;
const words = (selector?: string) => wordsOf(selector ? page().querySelector(selector) : page());
const button = (name: string) => [...page().querySelectorAll('button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent).trim().startsWith(name))!;
const option = (name: string) => [...page().querySelectorAll('mat-checkbox')].find((b) => b.textContent.includes(name))!.querySelector('input')!;
const settle = async () => {
  for (let i = 0; i < 8; i++) await made.whenStable();
};
const show = async () => {
  made = TestBed.createComponent(ImportPage);
  await settle();
};
const give = async (name = 'fills.csv', text = 'x') => {
  const field = page().querySelector<HTMLInputElement>('input[type=file]')!;
  Object.defineProperty(field, 'files', { value: [new File([text], name)], configurable: true });
  field.dispatchEvent(new Event('change'));
  await settle();
};
const choose = async (selector: string, value: string) => {
  page().querySelector<HTMLElement>(selector)!.click();
  await settle();
  [...document.querySelectorAll<HTMLElement>('mat-option')].find((o) => o.textContent.trim() === value)!.click();
  await settle();
};
const openFix = async () => {
  page().querySelectorAll<HTMLElement>('[role=tab]')[1]!.click();
  await settle();
};
const side = 'aside[aria-label="Result of the check"]';

beforeEach(() => {
  f = fakes();
  TestBed.configureTestingModule({ providers: [...provideFakes(f), provideRouter([]), provideIcons()] });
});

describe('a CSV or JSON file', () => {
  it('shows the four counts, the rejected rows with their reasons, and the first rows before anything is stored', async () => {
    await show();
    expect([words().includes('Drop a file with your trades here'), page().querySelector(side)]).toEqual([true, null]);
    await give();
    expect(words('tp-file-field')).toContain('fills.csv 7 rows, 6 columns. 5 columns recognised, 1 not.');
    expect(words('tp-counts')).toBe('2 In order: Ready to import 1 To review: Rejected 1 Information: Already imported 0 Information: Possible duplicates');
    expect(words(side)).toContain('Row 6 Quantity: −5 Quantity must be greater than 0.');
    expect(words('tp-data-table')).toMatch(/First rows .*2026-08-03 09:55:04 ARM Buy 28 \$226\.27/);
    [...page().querySelectorAll<HTMLButtonElement>(`${side} button`)].find((b) => b.textContent.includes('Download'))!.click();
    expect(f.download.files[0]![0]).toBe('rejected_rows.csv');
    expect(f.imports.save).not.toHaveBeenCalled();
  });

  it('suggests the columns, and another choice is checked at once', async () => {
    await show();
    await give();
    const columns = () => [...page().querySelectorAll('table[aria-label=Columns] tr.mat-mdc-row')].map(wordsOf);
    expect(columns().slice(0, 2)).toEqual(['Symbol ticker ARM', 'Side action BUY']);
    expect(columns()).toHaveLength(6);
    button('Show all 7 fields').click();
    await settle();
    expect(columns().at(-1)).toMatch(/^Trader optional/);
    await choose('[aria-label="Column for Fees"]', 'note');
    expect(f.imports.check.mock.lastCall![2].mapping['fees']).toBe('note');
    await choose('[aria-label="Column for Side"]', 'Choose');
    expect(words(side)).toContain('Choose a column for: Side.');
    expect(button('Import')).toBeUndefined();
  });

  it('names the columns when more than one fits', async () => {
    f.imports.read.mockResolvedValue(content({ fields: content().fields.map((x) => (x.name === 'price' ? { ...x, column: null, options: ['price', 'note'] } : x)) }));
    await show();
    await give();
    expect(words('table[aria-label=Columns]')).toContain('More than one fits: price, note. Choose one.');
  });

  it('asks for the time zone in place of counts that mean nothing yet', async () => {
    f.imports.check.mockResolvedValueOnce(fileCheck({ accepted: 0, rejected: 7, rejectedRows: [rejected(1, 'AMBIGUOUS_TIME')] }));
    await show();
    await give();
    expect([words(side).includes('The times in this file have no time zone.'), page().querySelector('tp-counts')]).toEqual([true, null]);
    await choose('#zone', 'America/New_York');
    expect([f.imports.check.mock.lastCall![2].timeZone, words('tp-counts').startsWith('2 In order: Ready')]).toEqual(['America/New_York', true]);
  });

  it('every other choice is part of the next check', async () => {
    await show();
    await give();
    const format = page().querySelector<HTMLInputElement>('#date-format')!;
    format.value = '%d.%m.%Y %H:%M';
    format.dispatchEvent(new Event('change'));
    option('A SELL can also open a short position').click();
    await settle();
    expect(f.imports.check.mock.lastCall![2]).toMatchObject({ dateFormat: '%d.%m.%Y %H:%M', sellMayOpenShort: true });
    button('One completed trade').click();
    await settle();
    expect(f.imports.read.mock.lastCall![2]).toBe('ROUND_TRIP');
  });

  it('more than five rejected rows have a table of their own', async () => {
    f.imports.check.mockResolvedValue(fileCheck({ rejected: 12, rejectedRows: Array.from({ length: 12 }, (_, i) => rejected(i + 1)) }));
    await show();
    await give();
    expect([page().querySelectorAll(`${side} li`).length, words(side).includes('These are the first 5 of 12 reasons.')]).toEqual([5, true]);
    expect([...page().querySelectorAll('tp-data-table h2')].map((h) => h.textContent)).toEqual(['First rows', 'All rejected rows']);
  });

  it('keeps possible duplicates only when the user says so', async () => {
    f.imports.check.mockResolvedValue(fileCheck({ accepted: 1, candidates: [4, 5], feesMissing: true }));
    await show();
    await give();
    expect([button('Import 1 fill').textContent.trim(), words(side).includes('Results will be shown gross')]).toEqual(['Import 1 fill', true]);
    button('Keep all').click();
    await settle();
    button('Import 3 fills').click();
    await settle();
    expect(f.imports.save.mock.lastCall![3]).toEqual({ acceptRows: [4, 5], confirmRepeat: false, isDemo: false });
  });

  it('asks before the same file is imported again', async () => {
    f.imports.check.mockResolvedValue(fileCheck({ isRepeat: true }));
    await show();
    await give('demo_fills.csv');
    expect([words(side).includes('This file was imported before.'), button('Import 2 fills').disabled, option('Mark as demo data').checked]).toEqual([true, true, true]);
    option('Import it again').click();
    await settle();
    button('Import 2 fills').click();
    await settle();
    expect(f.imports.save.mock.lastCall![3]).toEqual({ acceptRows: [], confirmRepeat: true, isDemo: true });
  });

  it('a file can be dropped, and an empty one is refused', async () => {
    await show();
    const drop = Object.assign(new Event('drop', { cancelable: true }), { dataTransfer: { files: [new File(['x'], 'dropped.json')] } });
    page().querySelector('.border-dashed')!.dispatchEvent(drop);
    expect(drop.defaultPrevented).toBe(true); // Else the browser would leave the website and open the file
    await settle();
    expect(words('tp-file-field')).toContain('dropped.json');
    await give('empty.csv', '');
    expect(words('tp-file-field [role=alert]')).toBe('empty.csv is empty.');
  });

  it('says why a file cannot be read', async () => {
    f.imports.read.mockRejectedValue(new Problem('IMPORT_REJECTED', 'The file has no rows.'));
    await show();
    await give();
    expect([words(side).includes('The file has no rows.'), button('Import')]).toEqual([true, undefined]);
  });
});

describe('FIX messages', () => {
  it('shows the counts, what was not used, the orders, and every message', async () => {
    await show();
    await openFix();
    await give('a.fix');
    expect(words('tp-fix-import tp-counts')).toBe('2 In order: Valid messages 1 To review: Rejected 0 Information: Repeated 1 Information: Orders');
    expect(words('tp-fix-import aside')).toContain('1 message with a wrong checksum. Changed or cut off on the way.');
    expect(words('tp-fix-import aside')).toContain('Message 2: No execution found');
    const tables = [...page().querySelectorAll('tp-fix-import tp-data-table')].map(wordsOf);
    expect(tables[0]).toMatch(/Orders .*F1 AAPL Buy 200 200 \$330\.34 2 In order: Filled/);
    expect(tables[1]).toMatch(/Messages .*3 8 F1 .*Bad checksum/);
    button('Import the log').click();
    await settle();
    expect(f.imports.saveFix.mock.lastCall![2]).toEqual({ acceptRows: [], confirmRepeat: false, isDemo: false });
  });

  it('can be pasted', async () => {
    await show();
    await openFix();
    button('Paste messages').click();
    await settle();
    page().querySelector('textarea')!.value = '8=FIX.4.4|35=8|';
    button('Check the messages').click();
    await settle();
    expect(words('tp-fix-import tp-file-field')).toContain('Pasted messages 3 messages in FIX 4.4 make 1 order.');
    expect(await f.imports.checkFix.mock.lastCall![1].text()).toBe('8=FIX.4.4|35=8|');
  });

  it('one sentence replaces the notes of a log that was imported before', async () => {
    f.imports.checkFix.mockResolvedValue(fixCheck({ isRepeat: true }));
    await show();
    await openFix();
    await give('a.fix');
    expect([words('tp-fix-import aside').includes('This log was imported before.'), words('tp-fix-import aside').includes('No execution found'), button('Import the log').disabled]).toEqual([true, false, true]);
  });
});

describe('after an import', () => {
  const save = async () => {
    await show();
    await give();
    button('Import 2 fills').click();
    await settle();
  };

  it('says what was stored and shows the findings of the new trades', async () => {
    await save();
    expect(words('tp-import-done')).toContain('fills.csv is imported Imported 2 rows. 4 were rejected and 1 was a duplicate.');
    expect(words('tp-import-done tp-data-table')).toMatch(/2 trades analysed\. 1 has findings\..*MSFT .*High slippage/);
    button('Analysis of MSFT').click();
    expect([f.address.opened.at(-1)?.page, f.address.place().trade]).toEqual(['/blotter', 'b']);
    button('Import another file').click();
    await settle();
    expect(words()).toContain('Drop a file with your trades here');
  });

  it('a check that did not work does not hide that the trades are stored', async () => {
    f.imports.findings.mockResolvedValue(newFindings({ summary: '', findings: [], missingPrices: 'No prices for ARM.', problem: { code: 'NO_PRICES', message: 'The prices do not answer.', reasons: [] } }));
    await save();
    expect(words('tp-import-done')).toContain('fills.csv is imported');
    expect(words('tp-import-done')).toContain('The prices do not answer.');
    expect(words('tp-import-done')).toContain('No prices for ARM.');
  });

  it('an import that did not work keeps the file and says why', async () => {
    f.imports.save.mockRejectedValue(new Problem('DATABASE_UNAVAILABLE', 'The database does not answer.'));
    await save();
    expect([words(side).includes('The database does not answer.'), button('Import 2 fills').disabled]).toEqual([true, false]);
  });
});
