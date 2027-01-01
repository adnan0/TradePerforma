import { readFile } from 'node:fs/promises';

import type { Page } from '@playwright/test';

import { deleteSession, expect, panel, rows, sample, test, ticket } from './page';

const check = (page: Page) => page.getByRole('complementary', { name: 'Result of the check' });
const counts = async (page: Page) => (await check(page).getByRole('status').innerText()).replace(/\D+/g, ' ').trim();
const choose = async (page: Page, name: RegExp | string, option: string) => {
  await page.getByRole('combobox', { name }).click();
  await page.getByRole('option', { name: option, exact: true }).click();
};
const session = async (page: Page, name: string) => {
  await page.goto('/import');
  await page.locator('button[aria-haspopup=menu]').first().click(); // The open session, whichever it is
  await page.getByRole('menuitem', { name: 'New session' }).click();
  await ticket(page).getByLabel('Name').fill(name);
  await ticket(page).getByRole('button', { name: 'Create session' }).click();
  await expect(page.getByRole('button', { name: new RegExp(`^${name}`) })).toBeVisible();
};

test('the first visit: a session, a file, its findings, the analysis, and the overview', async ({ page }) => {
  // ---- there is no session yet
  let isFirst = true;
  await page.route('**/api/sessions', (route) => (isFirst && route.request().method() === 'GET' ? route.fulfill({ json: [] }) : route.continue()));
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Create your first session' })).toBeVisible();
  await page.getByRole('button', { name: 'Create session' }).click();
  await expect(page.getByText('Give the session a name.')).toBeVisible();
  await page.getByLabel('Session name').fill('First visit');
  await page.getByRole('checkbox', { name: /Simulated trading/ }).check();
  isFirst = false;
  await page.getByRole('button', { name: 'Create session' }).click();
  await expect(page).toHaveURL(/\/import\?session=/);
  await expect(page.getByRole('button', { name: /^First visit Simulated, 0 trades/ })).toBeVisible();

  // ---- the overview names the next step
  await page.getByRole('link', { name: 'Overview' }).click();
  await expect(page.getByRole('heading', { name: 'Next step: add your trades' })).toBeVisible();
  await page.getByRole('main').getByRole('link', { name: 'Import trades' }).first().click();

  // ---- the file is checked, and nothing is stored before the button
  await page.locator('input[type=file]').setInputFiles(sample('demo_with_errors.csv'));
  await expect(check(page).getByText('The times in this file have no time zone.')).toBeVisible();
  await choose(page, /^Time zone/, 'America/New_York');
  await expect(check(page).getByText('Ready to import')).toBeVisible();
  expect(await counts(page)).toBe('1 4 1 0');
  await expect(check(page).getByRole('listitem')).toHaveCount(4);
  await expect(page.getByRole('table', { name: 'First rows' }).getByRole('row')).toHaveCount(2);
  const saving = page.waitForEvent('download');
  await check(page).getByRole('button', { name: 'Download' }).click();
  const lines = (await readFile(await (await saving).path(), 'utf8')).trimEnd().split('\r\n');
  expect([lines.length, lines.some((x) => /(^|,)"?[=+@-]/.test(x))]).toEqual([5, false]); // Nothing that a spreadsheet would run

  // ---- stored, and the new trades are analysed at once
  await check(page).getByRole('button', { name: 'Import 1 fill' }).click();
  await expect(page.getByRole('heading', { name: 'demo_with_errors.csv is imported' })).toBeFocused();
  await expect(page.getByText('Imported 1 row. 4 were rejected and 1 was a duplicate.')).toBeVisible();
  await expect(page.getByText(/1 trade analysed\./)).toBeVisible();

  // ---- a file with completed trades, which has its own kind of row
  await page.getByRole('button', { name: 'Import another file' }).click();
  await page.locator('input[type=file]').setInputFiles(sample('demo_round_trips.json'));
  await expect(page.getByRole('radio', { name: 'One completed trade' })).toBeChecked();
  await check(page).getByRole('button', { name: /^Import \d+ trades?$/ }).click();
  await expect(page.getByRole('heading', { name: 'demo_round_trips.json is imported' })).toBeFocused();

  // ---- the results
  await page.getByRole('button', { name: 'Analyse all trades' }).click();
  await expect(page).toHaveURL(/\/overview\?.*run=/);
  await expect(page.getByRole('region', { name: 'Main figures' })).toContainText('Win rate');
  await expect(page.getByText('Demo data, not real results')).toBeVisible();
  await expect(page.getByRole('table', { name: 'Imports' }).getByRole('row').nth(2)).toContainText(/demo_with_errors\.csv\s*CSV\s*.*Imported\s*1\s*4\s*1/);
  await deleteSession(page, 'First visit');
});

test('the same file again needs a second yes', async ({ page }) => {
  await session(page, 'Twice');
  for (const isAgain of [false, true]) {
    await page.locator('input[type=file]').setInputFiles(sample('demo_round_trips.json'));
    const button = check(page).getByRole('button', { name: /^Import/ });
    if (isAgain) {
      await expect(check(page).getByText('This file was imported before.')).toBeVisible();
      await expect(button).toBeDisabled();
      break;
    }
    await expect(page.getByRole('radio', { name: 'One completed trade' })).toBeChecked();
    await button.click();
    await page.getByRole('button', { name: 'Import another file' }).click();
  }
  await deleteSession(page, 'Twice');
});

test('FIX messages from a file, and the same ones pasted', async ({ page }) => {
  await session(page, 'Log');
  await page.getByRole('tab', { name: 'FIX messages' }).click();
  await page.locator('input[type=file]').setInputFiles(sample('demo_orders.fix'));
  await expect(check(page).getByText('Valid messages')).toBeVisible();
  const first = await counts(page);
  await expect(check(page).getByText('1 message with a wrong checksum.')).toBeVisible();
  await expect(page.getByRole('table', { name: 'Orders' })).toBeVisible();

  await page.getByRole('button', { name: 'Paste messages' }).click();
  await page.getByLabel('FIX messages', { exact: true }).last().fill((await readFile(sample('demo_orders.fix'), 'latin1')).replaceAll('\x01', '|'));
  await page.getByRole('button', { name: 'Check the messages' }).click();
  await expect(check(page).getByText('Valid messages')).toBeVisible();
  expect(await counts(page)).toBe(first);
  await check(page).getByRole('button', { name: 'Import the log' }).click();
  await expect(page.getByRole('heading', { name: 'The pasted log is imported' })).toBeVisible();
  await page.getByRole('button', { name: 'Open the blotter' }).click();
  await expect(rows(page).first()).toBeVisible();
  await deleteSession(page, 'Log');
});

test('rows that could be separate fills wait for the user', async ({ page }) => {
  await session(page, 'Candidates');
  const line = 'AAPL,BUY,10,238.1,2025-03-07T10:00:05-05:00,1\n';
  await page.locator('input[type=file]').setInputFiles({ name: 'mine.csv', mimeType: 'text/csv', buffer: Buffer.from(`symbol,side,quantity,price,executed_at,fees\n${line.repeat(3)}`) });
  await expect(check(page).getByRole('heading', { name: 'Possible duplicates' })).toBeVisible();
  expect(await counts(page)).toBe('1 0 0 2');
  await expect(check(page).getByRole('checkbox', { name: /^Mark as demo data/ })).not.toBeChecked();
  await check(page).getByRole('combobox', { name: 'Rows to keep' }).click();
  await page.getByRole('option').first().click();
  await page.keyboard.press('Escape');
  await check(page).getByRole('button', { name: 'Import 2 fills' }).click();
  await expect(page.getByText('Imported 2 rows. 1 was a duplicate.')).toBeVisible();
  await deleteSession(page, 'Candidates');
});

test('the overview leads to the trades, to an older analysis, and to the ticket', async ({ page }) => {
  await page.goto('/overview');
  await page.getByRole('button', { name: 'Analyse all trades' }).click();
  const result = page.getByRole('region', { name: 'Result' });
  await expect(result).toBeVisible();
  const first = new URL(page.url()).searchParams.get('run');

  // ---- a finding opens its trades
  const finding = result.getByRole('listitem').getByRole('button').first();
  const name = (await finding.innerText()).split('\n').find((x) => /^[A-Z][a-z]/.test(x) && !x.endsWith(':'))!.trim();
  await finding.click();
  await expect(page).toHaveURL(/\/blotter\?/);
  await expect(rows(page).first()).toBeVisible();
  await expect(page.getByRole('combobox', { name: 'Findings' })).toContainText('1');
  await expect(rows(page).filter({ hasText: name }).first()).toBeVisible();

  // ---- a trade entered by hand arrives after the analysis
  await page.getByRole('link', { name: 'Overview' }).click();
  await page.getByRole('main').getByRole('button', { name: 'New trade' }).click();
  await ticket(page).getByLabel('Symbol', { exact: true }).fill('MSFT');
  await ticket(page).getByLabel('Quantity', { exact: true }).fill('10');
  for (const [label, value] of [['Fill time, date', '10 Mar 2025'], ['Fill time, time', '10:05:00'], ['Fill price', '380']] as const) await ticket(page).getByLabel(label, { exact: true }).first().fill(value);
  await ticket(page).getByRole('button', { name: 'Save and analyse' }).click();
  await expect(panel(page)).toContainText('MSFT Long 10');
  await page.getByRole('link', { name: 'Overview' }).click();
  await expect(page.getByText('1 trade ticket entered by hand')).toBeVisible();
  await expect(page.getByText('Trades arrived after this analysis')).toBeVisible();

  // ---- a new analysis, and back to the first one
  await page.getByRole('button', { name: 'Analyse all trades' }).click();
  await expect(page.getByText('Trades arrived after this analysis')).toBeHidden();
  await expect(page).not.toHaveURL(new RegExp(`run=${first}`));
  await page.getByRole('table', { name: 'Recent analyses' }).getByRole('button', { name: /^Open the analysis/ }).first().click();
  await expect(page).toHaveURL(new RegExp(`run=${first}`));
  await expect(page.getByText('Trades arrived after this analysis')).toBeVisible();

  // ---- a question opens the assistant, and is not sent
  await page.getByRole('link', { name: 'Which strategy had the best and the worst results?' }).click();
  await expect(page).toHaveURL(/\/assistant\?.*question=Which/);
  await expect(page.getByText('Nothing was sent')).toBeVisible();
});

test('a table is sorted by its numbers, searched, and saved', async ({ page }) => {
  await session(page, 'Table');
  await page.locator('input[type=file]').setInputFiles(sample('demo_executions.csv'));
  await choose(page, /^Time zone/, 'America/New_York');
  const table = page.getByRole('table', { name: 'First rows' });
  await expect(table).toBeVisible();
  await table.getByRole('button', { name: 'Price' }).click();
  const prices = (await table.locator('tbody tr td:nth-child(5)').allInnerTexts()).map((x) => Number(x.replace(/[$,]/g, '')));
  expect(prices).toEqual(prices.toSorted((a, b) => a - b));
  await page.getByRole('button', { name: 'Search in First rows' }).click();
  await page.getByLabel('Search text in First rows').fill('no such text');
  await expect(page.getByText('No row has this text.')).toBeVisible();
  await deleteSession(page, 'Table');
});
