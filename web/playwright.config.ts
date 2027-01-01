import { existsSync } from 'node:fs';
import { join } from 'node:path';

import { defineConfig } from '@playwright/test';

const ROOT = join(import.meta.dirname, '..');
/** Two parts can run side by side when each has its own port and its own TEST_DATABASE_URL. */
const PORT = Number(process.env['E2E_PORT'] ?? 8612);
/** The Python of the project. In GitHub Actions there is no `.venv`. */
const python = [join(ROOT, '.venv', 'Scripts', 'python.exe'), join(ROOT, '.venv', 'bin', 'python')].find((x) => existsSync(x)) ?? 'python';

/** The built website with the real API on the test database. Run `npm run build` first. */
export default defineConfig({
  testDir: 'e2e',
  workers: 1, // All tests use one database
  timeout: 30_000,
  expect: { timeout: 10_000 },
  forbidOnly: !!process.env['CI'],
  reporter: 'list',
  use: { baseURL: `http://localhost:${PORT}`, channel: 'chrome', viewport: { width: 1440, height: 900 }, trace: 'retain-on-failure' },
  webServer: { command: `"${python}" e2e/server.py --port ${PORT}`, url: `http://localhost:${PORT}`, timeout: 60_000, reuseExistingServer: false },
});
