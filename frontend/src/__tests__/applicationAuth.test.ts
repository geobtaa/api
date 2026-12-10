// @vitest-environment node
import { beforeEach, expect, it, vi } from 'vitest';
import { serverFetch } from '../../app/lib/server-api';
import { action as start } from '../../app/routes/auth.cilogon.start';
import { loader as callback } from '../../app/routes/auth.cilogon.callback';
import { loader as invite } from '../../app/routes/auth.invite';
import { action as logout } from '../../app/routes/auth.logout';
import { checkOrigin } from '../../app/lib/application-auth.server';

vi.mock('../../app/lib/server-api', () => ({ serverFetch: vi.fn() }));
const fetchMock = vi.mocked(serverFetch);
const args = (request: Request) => ({
  request,
  params: {},
  context: {},
  url: new URL(request.url),
  pattern: '/auth',
});
const post = (path: string, next = '/analytics') =>
  new Request('http://internal:3000' + path, {
    method: 'POST',
    headers: { Origin: 'https://example.org', Cookie: 'btaa_session_v2=test' },
    body: new URLSearchParams({ next }),
  });
beforeEach(() => {
  fetchMock.mockReset();
  vi.unstubAllEnvs();
  vi.stubEnv('AUTH_BASE_URL', 'https://example.org');
});
it('rejects cross-origin actions without contacting the API', async () => {
  expect(() =>
    checkOrigin(
      new Request('https://example.org/auth/logout', {
        method: 'POST',
        headers: { Origin: 'https://evil.example' },
      })
    )
  ).toThrow();
  expect(fetchMock).not.toHaveBeenCalled();
});
it('starts a full-document provider redirect with a safe return destination', async () => {
  fetchMock.mockResolvedValue(
    Response.json(
      { redirect: 'https://cilogon.org/authorize?state=test' },
      {
        headers: {
          'Set-Cookie':
            'btaa_oidc_flow=opaque; HttpOnly; Secure; SameSite=Lax; Path=/',
        },
      }
    )
  );
  const response = await start(
    args(post('/auth/cilogon/start', 'https://evil.example'))
  );
  expect(response.headers.get('Location')).toBe(
    'https://cilogon.org/authorize?state=test'
  );
  expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({
    next: '/analytics',
  });
  expect(response.headers.get('Set-Cookie')).toContain('HttpOnly');
});
it('preserves multiple callback cookies and does not expose the code in the redirect', async () => {
  const headers = new Headers();
  headers.append('Set-Cookie', 'btaa_session_v2=new; HttpOnly; Secure; Path=/');
  headers.append('Set-Cookie', 'btaa_oidc_flow=; Max-Age=0; Path=/');
  headers.append('Set-Cookie', 'btaa_enrollment=; Max-Age=0; Path=/');
  fetchMock.mockResolvedValue(
    Response.json({ next: '/analytics-reports/manifest.json' }, { headers })
  );
  const response = await callback(
    args(
      new Request(
        'https://example.org/auth/cilogon/callback?code=private&state=state',
        {
          headers: { Cookie: 'btaa_oidc_flow=existing' },
        }
      )
    )
  );
  expect(response.headers.getSetCookie()).toHaveLength(3);
  expect(response.headers.get('Location')).toBe(
    '/analytics-reports/manifest.json'
  );
  expect(response.headers.get('Cache-Control')).toBe('private, no-store');
  expect(
    new Headers(fetchMock.mock.calls[0][1]?.headers).get('Cookie')
  ).toContain('btaa_oidc_flow');
});
it('removes invitation tokens from the browser URL before rendering', async () => {
  fetchMock.mockResolvedValue(
    Response.json(
      {},
      { headers: { 'Set-Cookie': 'btaa_enrollment=opaque; HttpOnly' } }
    )
  );
  const response = await invite(
    args(new Request('https://example.org/auth/invite?token=private'))
  );
  expect(response.headers.get('Location')).toBe('/analytics/login?invited=1');
  expect(response.headers.get('Referrer-Policy')).toBe('no-referrer');
});
it('revokes the cookie and explains local-only logout', async () => {
  fetchMock.mockResolvedValue(
    Response.json(
      {},
      { headers: { 'Set-Cookie': 'btaa_session_v2=; Max-Age=0; Path=/' } }
    )
  );
  const response = await logout(args(post('/auth/logout')));
  expect(response.headers.get('Location')).toBe(
    '/analytics/login?logged_out=1'
  );
  expect(response.headers.get('Set-Cookie')).toContain('Max-Age=0');
});
it.each([400, 403, 429, 503])(
  'does not reflect provider errors (%s)',
  async (status) => {
    fetchMock.mockResolvedValue(
      new Response('sensitive provider detail', { status })
    );
    const response = await callback(
      args(
        new Request(
          'https://example.org/auth/cilogon/callback?code=private&state=state'
        )
      )
    );
    expect(response.headers.get('Location')).toMatch(
      /^\/analytics\/login\?error=/
    );
    expect(response.headers.get('Location')).not.toContain('private');
    expect(await response.text()).not.toContain('sensitive provider');
  }
);
