import { randomUUID } from 'node:crypto';
import { defineConfig } from '@playwright/test';

const baseURL = 'http://127.0.0.1:4193';
export default defineConfig({
  testDir: './conversation-tests',
  workers: 1,
  timeout: 60000,
  use: { baseURL },
  webServer: {
    command: 'npm run dev -- --host 127.0.0.1 --port 4193 --strictPort',
    env: {
      CONVERSATION_ENABLED: 'true',
      CONVERSATION_PILOT_TOKEN: randomUUID(),
      API_BASE_URL: 'http://127.0.0.1:1/api/v1',
      VITE_TURNSTILE_ENABLED: 'false',
    },
    url: baseURL + '/search',
    timeout: 120000,
  },
});
