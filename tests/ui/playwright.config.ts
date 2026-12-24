import { defineConfig, devices } from '@playwright/test'
export default defineConfig({
  testDir: '.', fullyParallel: true, workers: process.env.WORKERS ? +process.env.WORKERS : 4, timeout: 45_000, expect: { timeout: 8000 }, reporter: 'list', outputDir: '/tmp/results',
  use: { viewport: { width: 1280, height: 800 }, actionTimeout: 8000, permissions: [] },
  projects: [
    { name: 'chromium', use: { ...devices['Desktop Chrome'], viewport: { width: 1280, height: 800 } } },
    { name: 'webkit', use: { ...devices['Desktop Safari'], viewport: { width: 1280, height: 800 } }, grep: /@every/ }, // Safari
    { name: 'firefox', use: { ...devices['Desktop Firefox'], viewport: { width: 1280, height: 800 } }, grep: /@every/ },
  ],
})
