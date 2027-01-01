import type { Page } from '@playwright/test';

import { expect, openBlotter, panel, rows, sample, test, ticket } from './page';

interface Text {
  readonly text: string;
  readonly size: number;
  readonly contrast: number;
}

/** Every text on the screen with its size and its contrast to what is behind it (WCAG 2.2). Switched off controls may be weaker. */
const texts = (page: Page) =>
  page.evaluate(() => {
    const canvas = document.createElement('canvas').getContext('2d', { willReadFrequently: true })!;
    const over = (colors: string[]) => {
      canvas.clearRect(0, 0, 1, 1);
      for (const color of colors) {
        canvas.fillStyle = color;
        canvas.fillRect(0, 0, 1, 1);
      }
      return [...canvas.getImageData(0, 0, 1, 1).data].slice(0, 3);
    };
    const light = (rgb: number[]) => {
      const [r, g, b] = rgb.map((x) => x / 255).map((x) => (x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4));
      return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!;
    };
    const found: Text[] = [];
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const [text, element] = [walker.currentNode.textContent!.trim(), walker.currentNode.parentElement!];
      const style = getComputedStyle(element);
      const box = element.getBoundingClientRect();
      if (!text || box.width < 2 || box.height < 2 || style.visibility === 'hidden' || element.closest('svg, script, style, .sr-only, .cdk-visually-hidden, :disabled, [aria-hidden=true]')) continue;
      const behind: string[] = [];
      for (let e: Element | null = element; e; e = e.parentElement) behind.unshift(getComputedStyle(e).backgroundColor);
      const [front, back] = [light(over([...behind, style.color])), light(over(behind))];
      found.push({ text: text.slice(0, 40), size: parseFloat(style.fontSize), contrast: (Math.max(front, back) + 0.05) / (Math.min(front, back) + 0.05) });
    }
    return found;
  });

for (const look of ['light', 'dark'] as const) {
  test(`every text can be read in the ${look} look`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: look });
    await openBlotter(page);
    const check = async (least = 40) => {
      const all = await texts(page);
      expect(all.length).toBeGreaterThan(least);
      expect(all.filter((x) => x.size < 13)).toEqual([]);
      expect(all.filter((x) => x.contrast < 4.5)).toEqual([]);
    };
    await check();
    await page.getByRole('link', { name: 'Knowledge base' }).click();
    await expect(page.getByRole('heading', { name: 'Knowledge base is not in the new website yet' })).toBeVisible();
    await check(15);
    await page.goBack();
    await page.getByRole('combobox', { name: 'Strategy' }).click();
    await expect(page.getByRole('listbox')).toBeVisible();
    await check();
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: 'Columns' }).click();
    await expect(page.getByRole('menu')).toBeVisible();
    await check();
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: /^Analysis of/ }).first().click();
    await expect(panel(page).getByText('Scores, 100 is best')).toBeVisible();
    await check();
    await page.getByRole('button', { name: 'New trade' }).click();
    await ticket(page).getByRole('radio', { name: 'Algorithm' }).click();
    await ticket(page).getByRole('button', { name: 'Save and analyse' }).click();
    await expect(ticket(page).getByText('The ticket is not complete')).toBeVisible();
    await check();
  });
}

for (const look of ['light', 'dark'] as const) {
  test(`every text of the overview and the import can be read in the ${look} look`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: look });
    const check = async (least: number) => {
      const all = await texts(page);
      expect(all.length).toBeGreaterThan(least);
      expect(all.filter((x) => x.size < 13)).toEqual([]);
      expect(all.filter((x) => x.contrast < 4.5)).toEqual([]);
    };
    await page.goto('/overview');
    const analyse = page.getByRole('button', { name: 'Analyse all trades' });
    await expect(analyse.or(page.getByRole('region', { name: 'Result' })).first()).toBeVisible();
    if (await analyse.isVisible()) {
      await check(30);
      await analyse.click();
    }
    await expect(page.getByRole('region', { name: 'Main figures' })).toBeVisible();
    await check(80);

    await page.goto('/performance');
    for (const name of ['P&L curve', 'Breakdown', 'Findings', 'Trades', 'Data and method']) {
      await page.getByRole('tab', { name: new RegExp(`^${name}`) }).click();
      await expect(page.getByRole('tab', { name: new RegExp(`^${name}`) })).toHaveAttribute('aria-selected', 'true');
      await check(50);
    }
    for (const name of ['Prices of each symbol', 'Settings of this analysis']) await page.getByRole('button', { name }).click();
    await expect(page.getByRole('table', { name: 'Settings of this analysis' })).toBeVisible();
    await check(80);
    await page.getByRole('main').getByRole('button', { name: 'New analysis' }).first().click();
    await expect(ticket(page).getByRole('status')).toContainText('match');
    await check(15); // Of the window only

    await page.goto('/import');
    await expect(page.getByText('Drop a file with your trades here')).toBeVisible();
    await check(20);
    await page.locator('input[type=file]').setInputFiles(sample('demo_with_errors.csv'));
    await expect(page.getByText('The times in this file have no time zone.')).toBeVisible();
    await check(50);
    await page.getByRole('combobox', { name: /^Time zone/ }).click();
    await page.getByRole('option', { name: 'America/New_York' }).click();
    await expect(page.getByText('Ready to import')).toBeVisible();
    await check(60);
    await page.getByRole('tab', { name: 'FIX messages' }).click();
    await page.locator('input[type=file]').setInputFiles(sample('demo_orders.fix'));
    await expect(page.getByText('Valid messages')).toBeVisible();
    await check(60);

    await page.route('**/api/sessions', (route) => route.fulfill({ json: [] }));
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'Create your first session' })).toBeVisible();
    await check(15);
  });
}

test('the look is chosen once and stays', async ({ page }) => {
  await openBlotter(page);
  await page.getByRole('button', { name: 'Change between light and dark' }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await page.reload();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
});

test('the page is no wider than the window', async ({ page }) => {
  await openBlotter(page);
  for (const width of [1440, 1100, 820, 390]) {
    await page.setViewportSize({ width, height: 900 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  }
  await page.goto('/import');
  await page.locator('input[type=file]').setInputFiles(sample('demo_with_errors.csv'));
  await expect(page.getByText('The times in this file have no time zone.')).toBeVisible();
  for (const path of ['', '/overview', '/performance?tab=breakdown', '/performance?tab=findings', '/performance?tab=trades', '/performance?tab=data']) {
    if (path) await page.goto(path);
    await expect(page.getByRole('main').getByRole('table').first()).toBeVisible();
    for (const width of [1440, 1100, 820, 390]) {
      await page.setViewportSize({ width, height: 900 });
      expect([width, await page.evaluate(() => document.documentElement.scrollWidth)]).toEqual([width, width]);
    }
  }
});

test('everything can be done with the keyboard', async ({ page }) => {
  await openBlotter(page);
  await page.keyboard.press('Tab');
  await expect(page.getByRole('link', { name: 'Skip to the page' })).toBeFocused();
  await rows(page).first().getByRole('button', { name: /^Analysis/ }).focus();
  await page.keyboard.press('Enter');
  await expect(panel(page).getByRole('heading', { level: 2 })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(panel(page)).toBeHidden();
});
