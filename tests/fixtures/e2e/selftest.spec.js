// Runs against the self-test Splunk. Requires the helpers the action installed:
// this repo does not commit e2e/ucc/, so a missing install fails the require.
const { test, expect } = require('@playwright/test');
const ucc = require('./ucc/ucc-helpers');

test('the shared UCC helpers log in and reach splunkd', async ({ page }) => {
    await ucc.login(page);
    expect(new URL(page.url()).pathname).not.toMatch(/account\/login/);
    const rest = await ucc.restClient();
    const r = await rest.get('/services/apps/local/TA-selftest');
    expect(r.status, r.body).toBe(200);
});

test('the env from the calling step reaches the tests', async () => {
    expect(process.env.SELFTEST_MARKER).toBe('from-the-calling-step');
});
