import { defineConfig } from '@playwright/test';

const port = process.env.WP_E2E_PORT ?? '4173';

export default defineConfig({
  testDir: './tests/e2e',
  fullyParallel: false,
  workers: 1,
  timeout: 45_000,
  use: { baseURL: `http://127.0.0.1:${port}`, channel: 'chromium', trace: 'retain-on-failure', screenshot: 'only-on-failure' },
  webServer: [
    { command: 'bash ../scripts/e2e-backend.sh', url: 'http://127.0.0.1:8765/api/v1/health', reuseExistingServer: false, timeout: 30_000 },
    { command: `WP_API_PROXY=http://127.0.0.1:8765 npm run dev -- --port ${port} --strictPort`, url: `http://127.0.0.1:${port}`, reuseExistingServer: false, timeout: 30_000 },
  ],
});
