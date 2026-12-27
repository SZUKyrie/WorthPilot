import { expect, test } from '@playwright/test';
import type { ExecutionRecord, Run } from '../../src/types';

test('browser → API → independent worker → evidence → revised report', async ({ page }, testInfo) => {
  const pageErrors: string[] = [];
  page.on('pageerror', error => pageErrors.push(error.message));
  await page.goto('/');
  await expect(page.locator('html')).toHaveAttribute('lang', 'en');
  await expect(page).toHaveTitle('WorthPilot · Shop with evidence');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Find the right product. Know why.');
  const capabilitiesResponse = await page.request.get('/api/v1/capabilities');
  expect(capabilitiesResponse.ok()).toBe(true);
  expect(await capabilitiesResponse.json()).toMatchObject({ data_mode: 'demo', model_mode: 'scripted', agent_engine: 'dag' });
  await expect(page.getByText('Data: demo · Fictional products').first()).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath('workbench-desktop-empty.png'), fullPage: true });
  await page.getByRole('button', { name: 'Try a demo request' }).click();
  const firstSubmission = page.waitForResponse(response => response.request().method() === 'POST' && /\/api\/v1\/sessions\/[^/]+\/runs$/.test(new URL(response.url()).pathname));
  await page.getByRole('button', { name: /Start research/ }).click();
  const firstRun = await (await firstSubmission).json();
  const report = page.getByRole('region', { name: 'Decision report' });
  await expect(report).toBeVisible({ timeout: 20_000 });
  expect(await page.locator('main').innerText()).not.toMatch(/\p{Script=Han}/u);
  const workflow = page.locator('details.workflow-disclosure');
  await expect(workflow).toHaveJSProperty('open', false);
  await expect(workflow.locator('.execution-records')).toBeHidden();
  await expect(page.getByRole('region', { name: 'Current research overview' })).toBeVisible();
  await expect(page.locator('.run-stats')).toBeVisible();
  expect(await report.evaluate(element => {
    const disclosure = document.querySelector('details.workflow-disclosure');
    return disclosure !== null && Boolean(element.compareDocumentPosition(disclosure) & Node.DOCUMENT_POSITION_FOLLOWING);
  })).toBe(true);
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: testInfo.outputPath('workbench-desktop-result-collapsed.png'), fullPage: true });
  await workflow.locator(':scope > summary').filter({ hasText: 'View workflow' }).click();
  const execution = workflow.getByRole('region', { name: 'Execution records' });
  await expect(workflow.getByRole('complementary', { name: 'Current execution limits' })).toBeVisible();
  await expect(workflow.locator('details.event-log > summary')).toBeVisible();
  await expect(execution.getByText('Run engine: Dynamic DAG')).toBeVisible();
  await expect(execution.getByText('commerce_search', { exact: true })).toBeVisible();
  await expect(execution.getByText('compare_candidates', { exact: true })).toBeVisible();
  const referenceArguments = execution.locator('.execution-arguments').filter({ hasText: '"$ref"' }).first();
  await expect(referenceArguments.locator('pre')).not.toBeVisible();
  await referenceArguments.locator('summary').click();
  await expect(referenceArguments.locator('pre')).toBeVisible();
  await referenceArguments.locator('summary').click();
  await expect(execution.locator('.execution-arguments[open]')).toHaveCount(0);
  await expect(execution.locator('.execution-plan').first()).toHaveCSS('max-height', '600px');
  await expect(execution.locator('.execution-plan').first()).toHaveCSS('overflow-y', 'auto');
  const persistedExecution = await page.request.get(`/api/v1/runs/${firstRun.id}/execution`);
  expect(persistedExecution.ok()).toBe(true);
  const persisted: { records: ExecutionRecord[] } = await persistedExecution.json();
  const recordedRounds = new Set(persisted.records.flatMap(record =>
    (record.kind === 'plan' || record.kind === 'step' || record.kind === 'review') && typeof record.payload.round === 'number' && Number.isFinite(record.payload.round) ? [record.payload.round] : []));
  expect(persisted.records.some(record => record.kind === 'audit')).toBe(true);
  await expect(execution.locator('.execution-round')).toHaveCount(recordedRounds.size);
  await expect(execution.getByRole('heading', { name: /^Round\s*$/ })).toHaveCount(0);
  const audit = execution.getByRole('region', { name: 'Answer audit' });
  await expect(audit.getByText('Rules fallback (not a model audit)')).toBeVisible();
  await expect(audit.getByText('Answer audit passed')).toBeVisible();
  expect(await execution.innerText()).not.toMatch(/\p{Script=Han}/u);
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: testInfo.outputPath('workbench-desktop-workflow-expanded.png'), fullPage: true });
  const firstResult = await page.request.get(`/api/v1/runs/${firstRun.id}`);
  expect(firstResult.ok()).toBe(true);
  expect(await firstResult.json()).toMatchObject({ agent_engine: 'dag', tool_calls: 7, model_calls: 0 });
  await expect(report.getByRole('button', { name: /Check recommendation evidence/ })).toHaveCount(2);
  await expect(report.getByText('Does not meet requirements', { exact: true })).toHaveCount(3);
  await expect(report.getByText('Insufficient evidence', { exact: true })).toHaveCount(1);
  await report.getByRole('button', { name: /Check recommendation evidence/ }).first().click();
  await expect(page.getByRole('dialog').getByText('Constructed demo data, not a real merchant offer')).toBeVisible();
  await expect(page.getByRole('dialog').getByText('Demo products have no real merchant link')).toBeVisible();
  await page.keyboard.press('Escape');
  await page.locator('details.request-disclosure > summary').filter({ hasText: 'Refine your request' }).click();
  await page.locator('details.advanced-options > summary').click();
  await page.getByRole('spinbutton', { name: 'Minimum RAM / GB' }).fill('32');
  const secondSubmission = page.waitForResponse(response => response.request().method() === 'POST' && /\/api\/v1\/sessions\/[^/]+\/runs$/.test(new URL(response.url()).pathname));
  await page.getByRole('button', { name: /Submit version v2/ }).click();
  const secondRun = await (await secondSubmission).json();
  await expect(report.getByText('DECISION REPORT / REV 2')).toBeVisible({ timeout: 20_000 });
  await expect(workflow).toHaveJSProperty('open', false);
  await expect(workflow.locator('.execution-records')).toBeHidden();
  await workflow.locator(':scope > summary').click();
  await expect(execution.getByText('Reused result', { exact: true }).first()).toBeVisible();
  const secondResult = await page.request.get(`/api/v1/runs/${secondRun.id}`);
  expect(secondResult.ok()).toBe(true);
  expect(await secondResult.json()).toMatchObject({ agent_engine: 'dag', tool_calls: 0, model_calls: 0 });
  await expect(report.getByRole('button', { name: /Check recommendation evidence/ })).toHaveCount(1);
  await expect(report.getByRole('heading', { name: 'Fictional Pine Create 14' })).toBeVisible();
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: testInfo.outputPath('workbench-desktop-revised.png'), fullPage: true });
  await page.getByRole('button', { name: 'Version 1', exact: true }).click();
  await expect(report.getByText('DECISION REPORT / REV 1')).toBeVisible();
  await expect(workflow).toHaveJSProperty('open', false);
  await expect(report.getByRole('button', { name: /Check recommendation evidence/ })).toHaveCount(2);
  await page.reload();
  await page.locator('.history-item').first().click();
  await expect(report.getByText('DECISION REPORT / REV 2')).toBeVisible();
  await expect(workflow).toHaveJSProperty('open', false);
  expect(pageErrors).toEqual([]);
});

test('unknown shipping and tax never become zero total cost', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('button', { name: 'Try a demo request' }).click();
  await page.getByLabel('Price basis').click();
  await page.getByText('Total cost (shipping, tax, and fees)', { exact: true }).click();
  await page.getByRole('button', { name: /Start research/ }).click();
  const report = page.getByRole('region', { name: 'Decision report' });
  await expect(report).toBeVisible({ timeout: 20_000 });
  await expect(report.getByRole('button', { name: /Check recommendation evidence/ })).toHaveCount(0);
  await expect(report.getByText(/No recommendation is ready to publish/)).toBeVisible();
  await expect(report.getByText(/Unknown does not mean zero/).first()).toBeVisible();
});

test('mobile workbench has no page-level horizontal overflow', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'Find the right product. Know why.' })).toBeVisible();
  await expect(page.getByRole('button', { name: /Start research/ })).toBeEnabled();
  await page.screenshot({ path: testInfo.outputPath('workbench-mobile-empty.png'), fullPage: true });
  await page.getByRole('button', { name: 'Try a demo request' }).click();
  await page.getByRole('button', { name: /Start research/ }).click();
  await expect(page.getByRole('region', { name: 'Decision report' })).toBeVisible({ timeout: 20_000 });
  const workflow = page.locator('details.workflow-disclosure');
  await expect(workflow).toHaveJSProperty('open', false);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: testInfo.outputPath('workbench-mobile-result-collapsed.png'), fullPage: true });
  const comparison = page.locator('details.comparison-disclosure');
  await expect(comparison).toHaveJSProperty('open', false);
  await comparison.locator(':scope > summary').click();
  await expect(comparison.getByRole('table')).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await comparison.locator(':scope > summary').click();
  await workflow.locator(':scope > summary').click();
  await expect(workflow.getByRole('region', { name: 'Execution records' }).getByText('commerce_search', { exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: testInfo.outputPath('workbench-mobile-workflow-expanded.png'), fullPage: true });
});

test('stable preferences require explicit save and apply, survive a new session, and clear without changing the current request', async ({ page }) => {
  const runSubmissions: string[] = [];
  page.on('request', request => {
    if (request.method() === 'POST' && /\/api\/v1\/sessions\/[^/]+\/runs$/.test(new URL(request.url()).pathname)) runSubmissions.push(request.url());
  });
  await page.goto('/');
  const advanced = page.locator('details.advanced-options');
  await expect(advanced).toHaveJSProperty('open', false);
  await advanced.locator(':scope > summary').filter({ hasText: 'More filters' }).click();
  const preferences = advanced.getByRole('region', { name: 'Saved laptop preferences' });
  await preferences.getByRole('button', { name: 'Delete preferences', exact: true }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Confirm deletion' }).click();
  await expect(preferences.getByText('Saved preferences: Not set')).toBeVisible();
  await page.getByRole('button', { name: 'Try a demo request' }).click();
  await preferences.getByRole('combobox', { name: 'Preference draft (prioritized in selection order)' }).click();
  await page.locator('.ant-select-item-option').filter({ hasText: 'More storage' }).click();
  await page.keyboard.press('Escape');
  await expect(preferences.getByRole('button', { name: 'Save preferences' })).toBeDisabled();
  await preferences.getByRole('checkbox', { name: 'Confirm saving this draft as preferences across sessions' }).check();
  await preferences.getByRole('button', { name: 'Save preferences' }).click();
  await expect(preferences.getByText('Preferences saved. Your current request is unchanged.')).toBeVisible();
  await expect(preferences.getByText('Current soft preferences: Lower price')).toBeVisible();
  await preferences.getByRole('button', { name: 'Apply saved preferences' }).click();
  await expect(preferences.getByText('Current soft preferences: More storage')).toBeVisible();
  await expect(page.getByRole('spinbutton', { name: 'Budget limit' })).toHaveValue(/^1000(?:\.00)?$/);
  await page.getByRole('button', { name: '＋ New research' }).click();
  if (!await advanced.evaluate(element => (element as HTMLDetailsElement).open)) await advanced.locator(':scope > summary').click();
  await expect(preferences.getByText('Current soft preferences: Not set')).toBeVisible();
  await expect(preferences.getByText('Saved preferences: More storage')).toBeVisible();
  await expect(page.getByRole('spinbutton', { name: 'Budget limit' })).toHaveValue('');
  await preferences.getByRole('button', { name: 'Apply saved preferences' }).click();
  await expect(preferences.getByText('Current soft preferences: More storage')).toBeVisible();
  await expect(page.getByText('Choose a market', { exact: true })).toBeVisible();
  await expect(page.getByRole('spinbutton', { name: 'Budget limit' })).toHaveValue('');
  await preferences.getByRole('button', { name: 'Delete preferences', exact: true }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Confirm deletion' }).click();
  await expect(preferences.getByText('Preferences deleted. Your current request is unchanged.')).toBeVisible();
  await expect(preferences.getByText('Current soft preferences: More storage')).toBeVisible();
  const savedResponse = await page.request.get('/api/v1/preferences/laptop');
  expect(savedResponse.ok()).toBe(true);
  expect(await savedResponse.json()).toMatchObject({ category: 'laptop', preferences: [] });
  expect(runSubmissions).toEqual([]);
});

test('basic requirements stay visible while advanced filters and integrations are optional disclosures', async ({ page }) => {
  await page.goto('/');
  const advanced = page.locator('details.advanced-options');
  const integration = page.locator('details.integration-disclosure');
  await expect(advanced).toHaveJSProperty('open', false);
  await expect(integration).toHaveJSProperty('open', false);
  await expect(page.getByText('WorthPilot is designed for shopping across categories. This version supports laptop research; other categories are not connected yet.')).toBeVisible();
  const category = page.getByRole('combobox', { name: 'Product category' });
  await category.click();
  const unavailable = page.locator('.ant-select-item-option').filter({ hasText: 'Other products · Not connected yet' });
  await expect(unavailable).toHaveClass(/ant-select-item-option-disabled/);
  await page.keyboard.press('Escape');
  await expect(category.locator('xpath=ancestor::div[contains(@class,"ant-select")][1]')).toContainText('Laptops · Available in this version');
  await expect(page.getByRole('textbox', { name: 'What will you use it for?' })).toBeVisible();
  await expect(page.getByRole('combobox', { name: 'Shopping market' })).toBeVisible();
  await expect(page.getByRole('combobox', { name: 'Currency' })).toBeVisible();
  await expect(page.getByRole('spinbutton', { name: 'Budget limit' })).toBeVisible();
  await expect(page.getByRole('combobox', { name: 'Price basis' })).toBeVisible();
  await expect(advanced.locator('input[id="minimum_ram_gb"]')).toBeAttached();
  await expect(advanced.locator('input[id="minimum_ram_gb"]')).toBeHidden();
  await expect(integration.getByText('Live sources and integration status', { exact: true })).toBeHidden();
  await advanced.locator(':scope > summary').filter({ hasText: 'More filters' }).click();
  await expect(advanced.getByRole('spinbutton', { name: 'Minimum RAM / GB' })).toBeVisible();
  await expect(advanced.getByRole('spinbutton', { name: 'Minimum storage / GB' })).toBeVisible();
  await expect(advanced.getByRole('combobox', { name: 'Condition' })).toBeVisible();
  await expect(advanced.getByRole('combobox', { name: 'Preferences (in priority order; must-haves still apply)', exact: true })).toBeVisible();
  await expect(advanced.getByRole('checkbox', { name: /Include Xiaohongshu experiences and risk signals/ })).toBeVisible();
  await expect(advanced.getByRole('region', { name: 'Saved laptop preferences' })).toBeVisible();
  await expect(integration).toHaveJSProperty('open', false);
  await advanced.locator(':scope > summary').click();
  await expect(advanced).toHaveJSProperty('open', false);
  await integration.locator(':scope > summary').filter({ hasText: 'Sources and connections' }).click();
  await expect(integration.getByText('Live sources and integration status', { exact: true })).toBeVisible();
  await integration.locator(':scope > summary').click();
  await expect(integration).toHaveJSProperty('open', false);
  await integration.locator(':scope > summary').focus();
  await page.keyboard.press('Enter');
  await expect(integration).toHaveJSProperty('open', true);
  await page.keyboard.press('Space');
  await expect(integration).toHaveJSProperty('open', false);
  await expect(page.getByRole('button', { name: /Start research/ })).toBeVisible();
});

test('workflow stays collapsed over polling and toggles without new runs or tool and model calls', async ({ page }) => {
  const mutations: string[] = [];
  page.on('request', request => {
    const pathname = new URL(request.url()).pathname;
    if (pathname.startsWith('/api/v1/') && !['GET', 'HEAD', 'OPTIONS'].includes(request.method())) mutations.push(`${request.method()} ${pathname}`);
  });
  await page.goto('/');
  await page.getByRole('button', { name: 'Try a demo request' }).click();
  const submission = page.waitForResponse(response => response.request().method() === 'POST' && /\/api\/v1\/sessions\/[^/]+\/runs$/.test(new URL(response.url()).pathname));
  await page.getByRole('button', { name: /Start research/ }).click();
  const run: Run = await (await submission).json();
  await expect(page.getByRole('region', { name: 'Decision report' })).toBeVisible({ timeout: 20_000 });
  const workflow = page.locator('details.workflow-disclosure');
  const snapshotResponse = await page.request.get(`/api/v1/runs/${run.id}`);
  expect(snapshotResponse.ok()).toBe(true);
  const snapshot: Run = await snapshotResponse.json();
  expect(snapshot).toMatchObject({ agent_engine: 'dag', tool_calls: 7, model_calls: 0 });
  const initialMutations = [...mutations];
  expect(initialMutations).toEqual(['POST /api/v1/sessions', `POST /api/v1/sessions/${run.session_id}/runs`]);

  async function expectReadOnlyPoll(open: boolean) {
    const response = await page.waitForResponse(response => response.request().method() === 'GET' && new URL(response.url()).pathname === `/api/v1/runs/${run.id}`, { timeout: 10_000 });
    expect(response.ok()).toBe(true);
    expect(await response.json()).toMatchObject({ id: run.id, status: snapshot.status, tool_calls: snapshot.tool_calls, model_calls: snapshot.model_calls });
    await expect(workflow).toHaveJSProperty('open', open);
    await expect(page.locator('.run-stats').getByText('Tool attempts', { exact: true })).toBeVisible();
    await expect(page.locator('.run-stats').getByText('Model calls', { exact: true })).toBeVisible();
    await expect(page.locator('.run-stats').getByText('Evidence records', { exact: true })).toBeVisible();
    expect(mutations).toEqual(initialMutations);
  }

  await expect(workflow).toHaveJSProperty('open', false);
  await expect(workflow.locator('.execution-records')).toHaveCount(1);
  await expect(workflow.locator('.execution-limits')).toHaveCount(1);
  await expect(workflow.locator('.event-log')).toHaveCount(1);
  await expectReadOnlyPoll(false);
  await expectReadOnlyPoll(false);
  await expect(workflow.locator('.execution-records')).toBeHidden();
  await expect(workflow.locator('.execution-limits')).toBeHidden();
  await expect(workflow.locator('.event-log')).toBeHidden();
  await workflow.locator(':scope > summary').filter({ hasText: 'View workflow' }).click();
  await expect(workflow.getByRole('region', { name: 'Execution records' })).toBeVisible();
  await expectReadOnlyPoll(true);
  await workflow.locator(':scope > summary').click();
  await expectReadOnlyPoll(false);
  await expect(workflow.locator('.execution-records')).toBeHidden();
  expect(mutations).toEqual(initialMutations);
});

test('status, errors, counters and cancellation remain visible outside the collapsed workflow', async ({ page }) => {
  const activeRun: Run = {
    id: 'disclosure-active', session_id: 'disclosure-session-active', revision: 1, status: 'running', agent_engine: 'dag',
    request: { category: 'laptop', market: 'EBAY_US', currency: 'USD', budget: '1000', budget_basis: 'item', purpose: 'Offline browser layout test',
      minimum_ram_gb: 16, minimum_storage_gb: 512, condition: 'new', preferences: [] },
    data_mode: 'demo', model_mode: 'scripted', scenario: 'normal', error: null, report: null, clarifications: [],
    tool_calls: 0, model_calls: 0, created_at: '2026-12-24T00:00:00Z',
  };
  const failedRun: Run = { ...activeRun, id: 'disclosure-failed', session_id: 'disclosure-session-failed', status: 'failed',
    error: { code: 'timeout', message: 'Test source timed out; data mode was not changed' } };
  const runs = [activeRun, failedRun];
  const mutations: string[] = [];
  const unexpected: string[] = [];
  await page.route('**/api/v1/**', async route => {
    const request = route.request();
    const pathname = new URL(request.url()).pathname;
    if (request.method() !== 'GET') mutations.push(`${request.method()} ${pathname}`);
    const sessions = runs.map(run => ({ id: run.session_id, revision: run.revision, created_at: run.created_at, runs: [run] }));
    if (request.method() === 'GET') {
      if (pathname === '/api/v1/capabilities') return route.fulfill({ json: { data_mode: 'demo', model_mode: 'scripted', agent_engine: 'dag', blockers: [], demo_scenario: 'normal', markets: [{ market: 'EBAY_US', currency: 'USD' }] } });
      if (pathname === '/api/v1/preferences/laptop') return route.fulfill({ json: { category: 'laptop', revision: 0, preferences: [], updated_at: null } });
      if (pathname === '/api/v1/sessions') return route.fulfill({ json: sessions });
      const session = sessions.find(item => pathname === `/api/v1/sessions/${item.id}`);
      if (session) return route.fulfill({ json: session });
      for (const run of runs) {
        if (pathname === `/api/v1/runs/${run.id}`) return route.fulfill({ json: run });
        if (pathname === `/api/v1/runs/${run.id}/execution`) return route.fulfill({ json: { records: [] } });
        if (pathname === `/api/v1/runs/${run.id}/events` || pathname === `/api/v1/runs/${run.id}/evidence`) return route.fulfill({ json: [] });
        if (pathname === `/api/v1/runs/${run.id}/stream`) return route.fulfill({ status: 200, contentType: 'text/event-stream', body: '' });
      }
    }
    if (request.method() === 'POST' && pathname === `/api/v1/runs/${activeRun.id}/cancel`) {
      activeRun.status = 'cancelled';
      return route.fulfill({ json: activeRun });
    }
    unexpected.push(`${request.method()} ${pathname}`);
    return route.abort();
  });
  await page.goto('/');
  await expect(page.locator('.history-item')).toHaveCount(2);
  await page.locator('.history-item').first().click();
  const workflow = page.locator('details.workflow-disclosure');
  const overview = page.getByRole('region', { name: 'Current research overview' });
  await expect(workflow).toHaveJSProperty('open', false);
  await expect(overview.getByText('Running', { exact: true })).toBeVisible();
  await expect(overview.getByText('Tool attempts', { exact: true })).toBeVisible();
  await expect(overview.getByText('Model calls', { exact: true })).toBeVisible();
  await expect(overview.getByText('Evidence records', { exact: true })).toBeVisible();
  await expect(overview.getByRole('status')).toBeVisible();
  expect(mutations).toEqual([]);
  await overview.getByRole('button', { name: 'Cancel run' }).click();
  await expect(overview.getByText('Run cancelled. Late results will not be published.')).toBeVisible();
  await expect(overview.getByText('Cancelled', { exact: true })).toBeVisible();
  await expect(workflow).toHaveJSProperty('open', false);
  await page.locator('.history-item').last().click();
  await expect(overview.getByText('Failed', { exact: true })).toBeVisible();
  await expect(overview.getByText(failedRun.error!.message, { exact: true })).toBeVisible();
  await expect(overview.getByText('Error: timeout; no silent mode fallback.', { exact: true })).toBeVisible();
  await expect(overview.getByRole('button', { name: 'Cancel run' })).toHaveCount(0);
  await expect(workflow).toHaveJSProperty('open', false);
  expect(mutations).toEqual([`POST /api/v1/runs/${activeRun.id}/cancel`]);
  expect(unexpected).toEqual([]);
});
