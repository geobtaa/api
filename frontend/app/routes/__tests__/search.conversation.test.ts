// @vitest-environment node
import { randomUUID } from 'node:crypto';
import { afterEach, it, expect, vi } from 'vitest';
import { type ActionFunctionArgs } from 'react-router';
import { serverFetchWithTheme } from '../../lib/server-api';
import { action } from '../search.conversation';
import { joinPilot, canAsk } from '../../lib/conversation.server';

vi.mock('../../lib/server-api', () => ({ serverFetchWithTheme: vi.fn() }));

const token = randomUUID();
const invitation = randomUUID();

afterEach(() => {
  vi.unstubAllEnvs();
  vi.resetAllMocks();
});

function send(origin = 'http://localhost', site = 'http://localhost') {
  const request = new Request(site + '/search/conversation', {
    method: 'POST',
    headers: {
      Origin: origin,
      'content-type': 'application/json',
      'x-conversation-token': 'untrusted',
      'x-api-key': 'untrusted',
      'x-visit-token': 'visitor',
    },
    body: JSON.stringify({ message: 'Show me maps' }),
  });
  return action({ request } as ActionFunctionArgs);
}

it('keeps the pilot off by default and rejects cross-origin requests', async () => {
  vi.stubEnv('CONVERSATION_ENABLED', 'false');
  expect((await send()).status).toBe(403);
  vi.stubEnv('CONVERSATION_ENABLED', 'true');
  vi.stubEnv('CONVERSATION_PILOT_TOKEN', token);
  expect((await send('https://example.org')).status).toBe(403);
  expect(serverFetchWithTheme).not.toHaveBeenCalled();
});

it('forwards only trusted pilot credentials and preserves no-store and challenge headers', async () => {
  vi.stubEnv('CONVERSATION_ENABLED', 'true');
  vi.stubEnv('CONVERSATION_PILOT_TOKEN', token);
  vi.mocked(serverFetchWithTheme).mockResolvedValue(
    new Response('{}', {
      status: 403,
      headers: { 'X-Turnstile-Required': 'true' },
    })
  );
  const result = await send();
  expect(result.headers.get('cache-control')).toContain('no-store');
  expect(result.headers.get('x-turnstile-required')).toBe('true');
  const [, path, options] = vi.mocked(serverFetchWithTheme).mock.calls[0];
  expect(path).toBe('/search/conversation');
  const headers = new Headers(options?.headers);
  expect(headers.get('x-conversation-token')).toBe(token);
  expect(headers.get('x-api-key')).toBeNull();
  expect(result.headers.has('x-conversation-token')).toBe(false);
});

it('requires a signed invitation for remote browsers', async () => {
  vi.stubEnv('CONVERSATION_ENABLED', 'true');
  vi.stubEnv('CONVERSATION_PILOT_TOKEN', token);
  vi.stubEnv('CONVERSATION_INVITE_CODE', invitation);
  const url = 'https://library.example/search';
  expect(await canAsk(new Request(url))).toBe(false);
  expect(await joinPilot('wrong')).toBeNull();
  const cookie = await joinPilot(invitation);
  expect(cookie).toContain('HttpOnly');
  expect(await canAsk(new Request(url, { headers: { cookie: cookie! } }))).toBe(
    true
  );
});
