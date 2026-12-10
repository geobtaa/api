import { redirect } from 'react-router';
import { serverFetch } from './server-api';

export const analyticsHeaders = {
  'Cache-Control': 'private, no-store',
  'Referrer-Policy': 'no-referrer',
  'X-Robots-Tag': 'noindex, nofollow',
};

export async function requireAnalyticsSession(request: Request) {
  let response: Response;
  try {
    response = await serverFetch('/auth/session', {
      headers: { Cookie: request.headers.get('cookie') ?? '' },
      cache: 'no-store',
    });
  } catch {
    throw new Response('Analytics sign-in is temporarily unavailable', {
      status: 503,
      headers: analyticsHeaders,
    });
  }
  if (response.status === 401) {
    const url = new URL(request.url);
    throw redirect(
      `/analytics/login?next=${encodeURIComponent(url.pathname + url.search)}`,
      {
        headers: analyticsHeaders,
      }
    );
  }
  if (response.status === 403)
    throw new Response(
      'Analytics access is not authorized. Contact the project team.',
      {
        status: 403,
        headers: analyticsHeaders,
      }
    );
  if (!response.ok)
    throw new Response('Analytics sign-in is temporarily unavailable', {
      status: 503,
      headers: analyticsHeaders,
    });
  const session = (await response.json()) as {
    authenticated: boolean;
    permissions: string[];
  };
  if (!session.permissions?.includes('analytics:view'))
    throw new Response(
      'Analytics access is not authorized. Contact the project team.',
      {
        status: 403,
        headers: analyticsHeaders,
      }
    );
  return session;
}

export { safeNext } from '../../src/utils/authReturnPath';
