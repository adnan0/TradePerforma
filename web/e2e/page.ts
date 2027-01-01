import { join } from 'node:path';

import { test as base, expect, type Page } from '@playwright/test';

/** Every test fails when the page writes an error, for example about its Content-Security-Policy, or when it asks another server for anything. */
export const test = base.extend({
  page: async ({ page, baseURL }, use) => {
    const wrong: string[] = [];
    // The browser also writes a line for each request that the API refused with a reason (409 and 422). The page shows that reason
    page.on('console', (m) => (m.type() === 'error' || m.type() === 'warning') && !/status of (409|422)/.test(m.text()) && wrong.push(m.text()));
    page.on('pageerror', (e) => wrong.push(e.message));
    page.on('request', (r) => !/^(data|blob):/.test(r.url()) && !r.url().startsWith(baseURL!) && wrong.push(`asked ${r.url()}`));
    await use(page);
    expect(wrong).toEqual([]);
  },
});
export { expect };

/** A file of the small examples that the tests share with Python */
export const sample = (name: string) => join(import.meta.dirname, '..', '..', 'tests', 'fixtures', 'samples', name);
export const rows = (page: Page) => page.locator('tr.mat-mdc-row');
export const panel = (page: Page) => page.getByRole('region', { name: 'Analysis of the trade' });
export const ticket = (page: Page) => page.getByRole('dialog');

export async function openBlotter(page: Page): Promise<void> {
  await page.goto('/blotter');
  await expect(rows(page).first()).toBeVisible();
}

/** The open session, after the question. */
export async function deleteSession(page: Page, name: string): Promise<void> {
  await page.getByRole('button', { name: new RegExp(`^${name}`) }).click();
  await page.getByRole('menuitem', { name: 'Delete this session' }).click();
  await ticket(page).getByRole('button', { name: 'Delete session' }).click();
  await expect(page.getByRole('button', { name: new RegExp(`^${name}`) })).toBeHidden();
}

export interface Fill {
  readonly date: string;
  readonly time: string;
  readonly price: string;
}

/** Fills in one order of the ticket: the first one, or the closing one. */
export async function fillOrder(page: Page, fill: Fill, order: 'first' | 'last' = 'first'): Promise<void> {
  const at = (label: string) => ticket(page).getByLabel(label, { exact: true })[order]();
  await at('Fill time, date').fill(fill.date);
  await at('Fill time, time').fill(fill.time);
  await at('Fill price').fill(fill.price);
}
