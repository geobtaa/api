const FORWARDED_REQUEST_HEADERS = [
  'accept',
  'authorization',
  'x-api-key',
  'x-btaa-client-name',
  'x-btaa-client-channel',
  'x-btaa-client-version',
  'x-visit-token',
  'x-turnstile-session',
] as const;

const TURNSTILE_COOKIE_NAME = 'btaa_turnstile_session';

export function copyBrowserContextHeaders(
  source: Headers,
  requestUrl: URL
): Headers {
  const headers = new Headers();
  const authHeader = source.get('authorization') || '';
  const hasClientApiKey =
    Boolean(source.get('x-api-key')) || authHeader.startsWith('Bearer ');
  const shouldUseFrontendGate =
    !hasClientApiKey && !shouldBypassLocalTurnstileGate(requestUrl);

  FORWARDED_REQUEST_HEADERS.forEach((name) => {
    const value = source.get(name);
    if (value) headers.set(name, value);
  });

  if (shouldUseFrontendGate) {
    headers.set('x-btaa-turnstile-gate', 'frontend-search');
    if (!headers.has('x-turnstile-session')) {
      const turnstileCookie = extractCookie(
        source.get('cookie'),
        TURNSTILE_COOKIE_NAME
      );
      if (turnstileCookie) {
        headers.set('cookie', `${TURNSTILE_COOKIE_NAME}=${turnstileCookie}`);
      }
    }
  } else {
    stripFrontendGateMarkers(headers);
  }

  return headers;
}

function stripFrontendGateMarkers(headers: Headers) {
  headers.delete('x-btaa-turnstile-gate');
  headers.delete('x-btaa-client-channel');
  headers.delete('x-visit-token');
  headers.delete('cookie');
}

function shouldBypassLocalTurnstileGate(requestUrl: URL): boolean {
  if (isLocalTurnstileEnabled()) return false;

  return isLocalHostname(requestUrl.hostname);
}

function isLocalTurnstileEnabled(): boolean {
  return (
    isEnabledFlag(process.env.VITE_TURNSTILE_ENABLE_LOCAL) ||
    isEnabledFlag(import.meta.env.VITE_TURNSTILE_ENABLE_LOCAL)
  );
}

function isLocalHostname(hostname: string): boolean {
  return (
    hostname === 'localhost' ||
    hostname === '127.0.0.1' ||
    hostname === '::1' ||
    hostname === '[::1]'
  );
}

function isEnabledFlag(value: string | undefined): boolean {
  return ['1', 'true', 'yes', 'on'].includes(
    String(value || '')
      .trim()
      .toLowerCase()
  );
}

function extractCookie(
  cookieHeader: string | null,
  cookieName: string
): string | null {
  if (!cookieHeader) return null;

  const prefix = `${cookieName}=`;
  const cookie = cookieHeader
    .split(';')
    .map((part) => part.trim())
    .find((part) => part.startsWith(prefix));

  return cookie ? cookie.slice(prefix.length) : null;
}
