import { redirect } from 'react-router';
import { serverFetch } from './server-api';
import { analyticsHeaders, safeNext } from './analytics-auth.server';

export function publicOrigin(request: Request) {
  const configured = process.env.AUTH_BASE_URL || process.env.APPLICATION_URL;
  if (!configured && process.env.NODE_ENV === 'production') {
    throw new Response('Sign-in is not configured', {
      status: 503,
      headers: analyticsHeaders,
    });
  }
  return new URL(configured || request.url).origin;
}

export function checkOrigin(request: Request) {
  if (
    request.method !== 'POST' ||
    request.headers.get('Origin') !== publicOrigin(request)
  ) {
    throw new Response('Invalid request origin', {
      status: 403,
      headers: analyticsHeaders,
    });
  }
}

export function responseHeaders(response: Response) {
  const headers = new Headers(analyticsHeaders);
  // A successful callback sets the session and clears several transient cookies.
  for (const cookie of response.headers.getSetCookie())
    headers.append('Set-Cookie', cookie);
  return headers;
}

export async function authPost(
  request: Request,
  endpoint: string,
  body: object
) {
  try {
    return await serverFetch(`/auth/${endpoint}`, {
      method: 'POST',
      redirect: 'manual',
      cache: 'no-store',
      headers: {
        'Content-Type': 'application/json',
        Origin: publicOrigin(request),
        Cookie: request.headers.get('Cookie') ?? '',
      },
      body: JSON.stringify(body),
    });
  } catch {
    throw new Response(
      'Sign-in is temporarily unavailable. Please try again.',
      {
        status: 503,
        headers: analyticsHeaders,
      }
    );
  }
}

export function loginError(response: Response) {
  const error =
    response.status === 403
      ? 'access'
      : response.status === 429
        ? 'busy'
        : response.status >= 500
          ? 'unavailable'
          : 'signin';
  const headers = responseHeaders(response);
  // A failed enrollment must not trap an existing member in an expired invitation.
  for (const name of ['btaa_enrollment', 'btaa_oidc_flow']) {
    headers.append(
      'Set-Cookie',
      `${name}=; Max-Age=0; Path=/; HttpOnly; SameSite=Lax${
        process.env.NODE_ENV === 'production' ? '; Secure' : ''
      }`
    );
  }
  return redirect(`/analytics/login?error=${error}`, { headers });
}

export async function finishAuth(response: Response, external = false) {
  if (!response.ok) return loginError(response);
  const body = await response.json();
  let target = safeNext(body.next);
  if (external) {
    const url = new URL(body.redirect);
    if (url.origin !== 'https://cilogon.org' || url.pathname !== '/authorize') {
      throw new Response('Sign-in is temporarily unavailable', {
        status: 503,
        headers: analyticsHeaders,
      });
    }
    target = url.href;
  }
  return redirect(target, { status: 303, headers: responseHeaders(response) });
}
