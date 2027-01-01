import { readFile } from 'node:fs/promises';

import { expect, fillOrder, openBlotter, panel, rows, test, ticket } from './page';

test.beforeEach(({ page }) => openBlotter(page));

test('a trade is entered, analysed, closed, and deleted', async ({ page }) => {
  const count = page.getByRole('radio', { name: /^All/ });
  const before = Number((await count.innerText()).replace(/\D/g, ''));

  // ---- entered with an algorithm
  await page.getByRole('button', { name: 'New trade' }).click();
  const window = ticket(page);
  await window.getByLabel('Symbol', { exact: true }).fill('aapl');
  await window.getByLabel('Quantity', { exact: true }).fill('1,00');
  await window.getByLabel('Strategy', { exact: true }).fill('E2E-1');
  await window.getByRole('radio', { name: 'Algorithm' }).click();
  await window.getByLabel('Max % of volume', { exact: true }).fill('10');
  await window.getByLabel('Order time, date').fill('7 Mar 2025');
  await window.getByLabel('Order time, time').fill('10:00');
  await fillOrder(page, { date: '3/7/2025', time: '100005', price: '$238.10' });
  await window.getByLabel('Planned stop', { exact: true }).fill('237');
  await window.getByLabel('Planned target', { exact: true }).fill('238.50');
  await expect(window.getByText('Ready to save')).toBeVisible();
  await window.getByRole('tab', { name: 'Execution report' }).click();
  await expect(window.getByRole('table', { name: 'Execution report' })).toContainText(/LastPx ?238\.1/);

  // ---- a click beside the window keeps it
  await page.mouse.click(5, 5);
  await expect(window).toBeVisible();
  await window.getByRole('button', { name: 'Save and analyse' }).click();
  await expect(window).toBeHidden();

  // ---- its findings, also after a reload
  await expect(panel(page)).toContainText('AAPL Long 100');
  await expect(panel(page)).toContainText('Low risk/reward.');
  await expect(panel(page).getByRole('img', { name: /^Price from/ })).toBeVisible();
  await expect(count).toContainText(String(before + 1));
  await page.reload();
  await expect(panel(page)).toContainText('AAPL Long 100');
  await panel(page).getByRole('tab', { name: /FIX messages/ }).click();
  await expect(panel(page)).toContainText(/TargetStrategy\s*1\s*VWAP/);

  // ---- closed
  await panel(page).getByRole('tab', { name: 'Analysis' }).click();
  await panel(page).getByRole('button', { name: 'Close this position' }).click();
  await expect(ticket(page).getByLabel('Quantity', { exact: true })).toHaveValue('100');
  await fillOrder(page, { date: '7 Mar 2025', time: '10:45:10', price: '238.30' });
  await ticket(page).getByRole('button', { name: 'Save and analyse' }).click();
  await expect(panel(page)).toContainText('+$20.00');
  await expect(rows(page).filter({ hasText: 'E2E-1' })).toHaveCount(0); // The narrow table has no strategy, and there is still one row for the trade
  await expect(count).toContainText(String(before + 1));

  // ---- deleted, the closing order first
  for (const left of [before + 1, before]) {
    await panel(page).getByRole('button', { name: 'Delete ticket' }).last().click();
    await ticket(page).getByRole('button', { name: 'Delete ticket' }).click();
    await expect(panel(page)).toBeHidden();
    await expect(count).toContainText(String(left));
    if (left > before) {
      await page.getByRole('radio', { name: /^Open/ }).click();
      await page.getByRole('button', { name: /Analysis of AAPL, 7 Mar/ }).first().click();
      await expect(panel(page).getByRole('button', { name: 'Close this position' })).toBeVisible();
    }
  }
});

test('a closed trade is entered at once, and the same one again only after a question', async ({ page }) => {
  for (const again of [false, true]) {
    await page.getByRole('button', { name: 'New trade' }).click();
    const window = ticket(page);
    await window.getByLabel('Symbol', { exact: true }).fill('MSFT');
    await window.getByRole('radio', { name: 'Sell short' }).click();
    await window.getByLabel('Quantity', { exact: true }).fill('10');
    await fillOrder(page, { date: '7 Mar 2025', time: '10:05:00', price: '390' });
    await window.getByRole('switch', { name: 'The position is already closed' }).click();
    await fillOrder(page, { date: '7 Mar 2025', time: '10:35:00', price: '389' }, 'last');
    await window.getByRole('button', { name: 'Save and analyse' }).click();
    if (again) {
      await expect(window.getByRole('alert')).toContainText('The blotter already has a fill');
      await expect(window.getByRole('button', { name: 'Save and analyse' })).toBeDisabled();
      await window.getByRole('button', { name: 'Cancel' }).click();
    } else {
      await expect(panel(page)).toContainText('MSFT Short 10');
      await expect(panel(page)).toContainText('+$10.00');
    }
    await expect(window).toBeHidden();
  }
});

test('what is missing is said in words, and nothing is saved', async ({ page }) => {
  await page.getByRole('button', { name: 'New trade' }).click();
  await ticket(page).getByLabel('Fees in USD', { exact: true }).fill('free');
  await ticket(page).getByRole('button', { name: 'Save and analyse' }).click();
  await expect(ticket(page).getByRole('alert').filter({ hasText: 'The ticket is not complete' })).toContainText('Fees must be a number');
  await expect(ticket(page).getByRole('alert').filter({ hasText: 'The ticket is not complete' })).toContainText(/Symbol .*Fill price/s);
  await ticket(page).getByRole('button', { name: 'Close without saving' }).click();
  await expect(ticket(page)).toBeHidden();
});

test('the day can be chosen in the calendar', async ({ page }) => {
  await page.getByRole('button', { name: 'New trade' }).click();
  await ticket(page).getByLabel('Fill time, date').fill('3/7/2025');
  await ticket(page).getByRole('group', { name: 'Fill time' }).getByRole('button', { name: 'Open calendar' }).click();
  await page.getByRole('button', { name: 'March 10, 2025' }).click();
  await expect(ticket(page).getByLabel('Fill time, date')).toHaveValue('10 Mar 2025');
});

test('the table is filtered, sorted, and saved', async ({ page }) => {
  await page.getByLabel('Symbol', { exact: true }).fill('tsla');
  await expect(rows(page).filter({ hasNotText: 'TSLA' })).toHaveCount(0);
  await page.getByRole('combobox', { name: 'Broker' }).click();
  await page.getByRole('option', { name: 'DemoBroker A' }).click();
  await page.keyboard.press('Escape');
  await expect(rows(page).filter({ hasNotText: 'DemoBroker A' })).toHaveCount(0);

  await page.getByRole('button', { name: /P&L$/ }).click();
  const results = (await page.locator('tp-money').allInnerTexts()).map((x) => Number(x.replace('−', '-').replace(/[^\d.-]/g, '')));
  expect(results.length).toBeGreaterThan(3);
  expect(results).toEqual(results.toSorted((a, b) => a - b));

  const saving = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Download these trades' }).click();
  const lines = (await readFile(await (await saving).path(), 'utf8')).trimEnd().split('\r\n');
  expect([lines.length - 1, lines[0]!.startsWith('\uFEFFSymbol,Side,Quantity')]).toEqual([await rows(page).count(), true]);

  await page.getByRole('button', { name: 'Columns' }).click();
  await page.getByRole('menuitemcheckbox', { name: 'Broker' }).click();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('columnheader', { name: 'Broker' })).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole('columnheader', { name: 'Exit' })).toBeVisible();
  await expect(page.getByRole('columnheader', { name: 'Broker' })).toHaveCount(0);
});

test('the next page starts at the top of the table', async ({ page }) => {
  await page.getByRole('button', { name: 'Next page' }).click();
  await expect(page.getByText(/51 to 100 of/)).toBeAttached();
  await expect(page.getByRole('columnheader', { name: 'Symbol' })).toBeInViewport();
});

test('selected trades become one analysis', async ({ page }) => {
  await rows(page).filter({ hasText: '$' }).getByRole('checkbox').nth(1).check();
  await rows(page).filter({ hasText: '$' }).getByRole('checkbox').nth(2).check();
  await page.getByRole('button', { name: 'Analyse 2 trades' }).click();
  await expect(page).toHaveURL(/\/performance\?.*run=/);
  await page.getByRole('navigation', { name: 'Pages' }).getByRole('link', { name: /^Blotter/ }).click();
  await expect(page.getByRole('navigation', { name: 'Pages' }).getByRole('link', { name: /^Blotter/ })).toHaveAttribute('aria-current', 'page');
  await page.goBack();
  await expect(page.getByRole('link', { name: 'Performance' })).toHaveAttribute('aria-current', 'page');
});

test('a question goes to the assistant without being sent', async ({ page }) => {
  await page.keyboard.press('Control+k');
  await page.keyboard.type('Which trades cost the most?');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/\/assistant\?.*question=Which/);
  await expect(page.getByText('Nothing was sent')).toBeVisible();
});

test('a session is created and deleted', async ({ page }) => {
  await page.getByRole('button', { name: /Demo trades/ }).click();
  await page.getByRole('menuitem', { name: 'New session' }).click();
  await ticket(page).getByLabel('Name').fill('Practice');
  await ticket(page).getByRole('checkbox').check();
  await ticket(page).getByRole('button', { name: 'Create session' }).click();
  await expect(page.getByText('Add your first trades')).toBeVisible();
  await page.getByRole('button', { name: /Practice/ }).click();
  await page.getByRole('menuitem', { name: 'Delete this session' }).click();
  await ticket(page).getByRole('button', { name: 'Delete session' }).click();
  await expect(rows(page).first()).toBeVisible();
});

test('an address opens its own page, session, and trade', async ({ page }) => {
  await page.goto('/performance');
  await expect(page).toHaveURL(/\/performance\?session=/);
  await page.goto('/blotter');
  await page.getByRole('button', { name: /^Analysis of/ }).nth(2).click();
  const name = await panel(page).getByRole('heading', { level: 2 }).innerText();
  const address = page.url();
  // A newer session, and the page that was open last, do not change what an address means
  await page.getByRole('button', { name: /Demo trades/ }).click();
  await page.getByRole('menuitem', { name: 'New session' }).click();
  await ticket(page).getByLabel('Name').fill('Newer');
  await ticket(page).getByRole('button', { name: 'Create session' }).click();
  await expect(page.getByText('Add your first trades')).toBeVisible();
  await page.goto(address);
  await expect(panel(page).getByRole('heading', { level: 2 })).toHaveText(name);
  await page.goBack();
  await page.getByRole('button', { name: /Newer/ }).click();
  await page.getByRole('menuitem', { name: 'Delete this session' }).click();
  await ticket(page).getByRole('button', { name: 'Delete session' }).click();
  await expect(rows(page).first()).toBeVisible();
});
