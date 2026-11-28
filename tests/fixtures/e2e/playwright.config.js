const { defineConfig } = require('@playwright/test');

module.exports = defineConfig({
    testDir: '.',
    testMatch: '*.spec.js',
    timeout: 180000,
    workers: 1,
    forbidOnly: !!process.env.CI,
    outputDir: 'e2e-results',
    use: {
        baseURL: process.env.SPLUNK_WEB_URL || 'http://localhost:8000',
        ignoreHTTPSErrors: true,
        screenshot: 'only-on-failure',
        trace: 'retain-on-failure',
    },
    reporter: [['list']],
});
