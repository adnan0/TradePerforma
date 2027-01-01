import { readFile } from 'node:fs/promises';

import type { Locator, Page } from '@playwright/test';

import { expect, fillOrder, panel, rows, test, ticket } from './page';

const tab = (page: Page, name: string) => page.getByRole('tab', { name: new RegExp(`^${name}`) });
const part = (page: Page, name: string) => page.getByRole('region', { name, exact: true });
const status = (page: Page) => ticket(page).getByRole('status');
const run = (page: Page) => ticket(page).getByRole('button', { name: 'Run analysis' });
const number = (text: string) => Number(/\d+/.exec(text.replaceAll(',', ''))![0]);

async function newAnalysis(page: Page): Promise<void> {
  await page.getByRole('main').getByRole('button', { name: 'New analysis' }).first().click();
  await expect(status(page)).toContainText('match');
}

/** The Escape key closes the list and not the window. */
async function closeList(page: Page): Promise<void> {
  await page.keyboard.press('Escape');
  await expect(page.locator('mat-option')).toHaveCount(0);
  await expect(ticket(page)).toBeVisible();
}

/** All trades of the demo session in one analysis, which the tests share */
async function openPerformance(page: Page, place = ''): Promise<void> {
  await page.goto(`/performance${place}`);
  await expect(page.getByRole('heading', { name: 'There is no analysis yet' }).or(part(page, 'Results'))).toBeVisible();
  if (await part(page, 'Results').isVisible()) return;
  await newAnalysis(page);
  await run(page).click();
  await expect(part(page, 'Results')).toBeVisible({ timeout: 25_000 });
  if (place) await page.goto(`/performance${place}`);
}

async function file(page: Page, button: Locator): Promise<string[]> {
  const saving = page.waitForEvent('download');
  await button.click();
  return (await readFile(await (await saving).path(), 'utf8')).trimEnd().split('\r\n');
}

test('the page has the results, and a reload shows the same tab and breakdown', async ({ page }) => {
  await openPerformance(page);
  for (const name of [/(Net|Gross) P&L/, /Win rate/, /Largest drawdown/]) await expect(part(page, 'Results')).toContainText(name);
  await expect(part(page, 'Execution quality')).toContainText('Efficiency');
  await expect(part(page, 'Slippage')).toContainText('Arrival slippage of all trades');
  await expect(page.getByRole('img', { name: /^Cumulative .* P&L/ })).toBeVisible();
  await expect(page.getByRole('img', { name: /^Drawdown/ })).toBeVisible();

  await tab(page, 'Breakdown').click();
  await page.getByRole('radio', { name: 'Direction' }).click();
  await expect(page).toHaveURL(/tab=breakdown&view=direction|view=direction.*tab=breakdown/);
  await expect(rows(page).filter({ hasText: 'Long' })).toBeVisible();
  await page.reload();
  await expect(tab(page, 'Breakdown')).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByRole('radio', { name: 'Direction' })).toBeChecked();
  await expect(rows(page).filter({ hasText: 'Long' })).toBeVisible();
});

test('each of the nine breakdowns has groups, and together they have all closed trades', async ({ page }) => {
  await openPerformance(page, '?tab=breakdown');
  const closed = number(await page.getByText(/closed trades?$/).first().innerText());
  for (const name of ['Strategy', 'Broker', 'Time of day', 'Peak hours', 'Market trend', 'Strategy and trend', 'Manual or algorithm', 'Direction', 'Symbol']) {
    await page.getByRole('radio', { name, exact: true }).click();
    await expect(page.getByRole('columnheader', { name, exact: true })).toBeVisible();
    const counts = (await rows(page).locator('td:nth-child(2)').allInnerTexts()).map(number);
    const note = page.getByText(/closed trades? without this information/);
    const without = (await note.count()) ? number(await note.innerText()) : 0;
    expect([name, counts.reduce((a, b) => a + b, 0) + without]).toEqual([name, closed]);
  }
});

test('the day below the mouse is shown in both charts', async ({ page }) => {
  await openPerformance(page);
  const [total, drawdown] = [page.getByRole('img', { name: /^Cumulative/ }), page.getByRole('img', { name: /^Drawdown/ })];
  const before = await drawdown.textContent();
  const day = async (chart: Locator) => (await chart.locator('text').allTextContents()).map((x) => /^\d{1,2} [A-Z][a-z]{2}(?=,)/.exec(x.trim())?.[0]).find(Boolean);
  const box = (await total.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await expect.poll(() => drawdown.textContent()).not.toBe(before);
  expect(await day(total)).toBeTruthy();
  expect(await day(drawdown)).toBe(await day(total));
  await page.mouse.move(box.x + 20, box.y - 200);
  await expect.poll(() => drawdown.textContent()).toBe(before);
});

test('findings by type, and the trade behind one', async ({ page }) => {
  await openPerformance(page, '?tab=findings');
  const all = number(await tab(page, 'Findings').innerText());
  const kinds = page.getByRole('radiogroup', { name: 'Type of finding' }).getByRole('radio');
  expect(number(await kinds.first().innerText())).toBe(all);
  const second = await kinds.nth(1).innerText();
  await kinds.nth(1).click();
  const lines = await file(page, page.getByRole('button', { name: 'Download Findings' }));
  expect(lines.length - 1).toBe(number(second));
  await rows(page).getByRole('button', { name: /^Analysis of/ }).first().click();
  await expect(page).toHaveURL(/\/blotter\?.*trade=/);
  await expect(page).not.toHaveURL(/tab=|view=/);
  await expect(panel(page).getByRole('heading', { level: 2 })).toBeVisible();
  await page.goBack();
  await expect(kinds.nth(1)).toBeChecked();
});

test('the trades are sorted, searched, and downloaded', async ({ page }) => {
  await openPerformance(page, '?tab=trades');
  const all = number(await tab(page, 'Trades').innerText());
  const result = page.getByRole('button', { name: /^(Net|Gross) P&L/ });
  await result.click();
  const cells = await rows(page).locator('td:nth-child(3)').allInnerTexts();
  const values = cells.filter((x) => x.includes('$')).map((x) => Number(x.replace('−', '-').replace(/[^-\d.]/g, '')));
  expect(values.length).toBeGreaterThan(3);
  expect(values).toEqual(values.toSorted((a, b) => a - b));
  const lines = await file(page, page.getByRole('button', { name: 'Download Trades' }));
  expect([lines.length - 1, lines[0]]).toEqual([all, expect.stringContaining('Trade,Side,Quantity,Opened,Closed,Entry price,Exit price')]);
  await page.getByRole('button', { name: 'Search in Trades' }).click();
  await page.getByRole('textbox').last().fill('no such trade');
  await expect(rows(page)).toHaveCount(0);
});

test('data and method shows the prices and the settings', async ({ page }) => {
  await openPerformance(page, '?tab=data');
  await expect(page.getByRole('heading', { name: 'Market data' })).toBeVisible();
  await expect(rows(page).filter({ hasText: 'Daily prices' })).toBeVisible();
  await page.getByRole('button', { name: 'Settings of this analysis' }).click();
  await expect(page.getByRole('table', { name: 'Settings of this analysis' })).toBeVisible();
  await page.getByRole('button', { name: 'Prices of each symbol' }).click();
  await expect(page.getByRole('table', { name: 'Prices of each symbol' })).toBeVisible();
});

test('a new analysis of some trades stands beside the earlier one', async ({ page }) => {
  await openPerformance(page);
  await expect(page.getByText(/closed trades?$/).first()).toBeVisible();
  const before = page.url();
  await newAnalysis(page);
  const all = number(await status(page).innerText());

  // ---- a limit counts the trades again, and one button takes it back
  const symbols = ticket(page).getByRole('combobox', { name: 'Symbols' });
  await symbols.click();
  await expect(page.locator('mat-option').first()).toBeVisible();
  await closeList(page);
  await symbols.click();
  const symbol = await page.locator('mat-option').first().innerText();
  await page.locator('mat-option').first().click();
  await closeList(page);
  await expect(symbols).toContainText(symbol);
  await expect.poll(async () => number(await status(page).innerText())).toBeLessThan(all);
  await ticket(page).getByRole('button', { name: 'All symbols' }).click();
  await expect.poll(async () => number(await status(page).innerText())).toBe(all);

  // ---- without any trades there is nothing to start
  const files = ticket(page).getByRole('option');
  for (let i = 0; i < (await files.count()); i++) await files.nth(i).click();
  await expect(run(page)).toBeDisabled();
  await files.first().click();
  await expect(run(page)).toBeEnabled();

  // ---- an entry that cannot be used is explained, and a click beside the window keeps it
  const limit = ticket(page).getByLabel(/^Loss limit per trade/);
  await limit.fill('much');
  await limit.blur();
  await expect(ticket(page)).toContainText('Must be an amount above 0');
  await expect(run(page)).toBeDisabled();
  await page.mouse.click(5, 5);
  await limit.fill('1');
  await expect(run(page)).toBeEnabled();
  await run(page).click();
  await expect(ticket(page)).toBeHidden({ timeout: 25_000 });
  await expect(page).not.toHaveURL(before);
  await expect(page).toHaveURL(/run=/);

  // ---- the limit is used, and the earlier analysis is still there
  await tab(page, 'Findings').click();
  await expect(page.getByText(/^Not checked, because no limit is set/)).not.toContainText('loss limit per trade');
  await page.getByRole('main').getByRole('button', { name: /^Analysis \d/ }).click();
  const menu = page.getByRole('menu');
  expect(await menu.getByRole('menuitemradio').or(menu.getByRole('menuitem')).count()).toBeGreaterThan(1);
});

test('trades that arrive later are not in the analysis, and the page says so', async ({ page }) => {
  await openPerformance(page);
  await expect(page.getByText('Trades arrived after this analysis')).toBeHidden();
  await page.goto('/blotter');
  await page.getByRole('button', { name: 'New trade' }).click();
  await ticket(page).getByLabel('Symbol', { exact: true }).fill('AAPL');
  await ticket(page).getByLabel('Quantity', { exact: true }).fill('10');
  await fillOrder(page, { date: '7 Mar 2025', time: '10:20:00', price: '238.10' });
  await ticket(page).getByRole('button', { name: 'Save and analyse' }).click();
  await expect(ticket(page)).toBeHidden();
  await page.getByRole('link', { name: 'Performance' }).click();
  await expect(page.getByText('Trades arrived after this analysis, so these figures do not include them.')).toBeVisible();
  await page.getByRole('status').getByRole('button', { name: 'New analysis' }).click();
  await expect(ticket(page).getByRole('option', { name: 'Trade tickets (1)' })).toBeVisible();
});
