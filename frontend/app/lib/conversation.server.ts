import { createCookie } from 'react-router';
import { randomUUID, timingSafeEqual } from 'node:crypto';

export function configured() {
  return (
    process.env.CONVERSATION_ENABLED === 'true' &&
    !!process.env.CONVERSATION_PILOT_TOKEN
  );
}

function inviteCookie() {
  return createCookie('geoportal_pilot', {
    httpOnly: true,
    secure: true,
    sameSite: 'strict',
    path: '/',
    maxAge: 28800,
    secrets: [process.env.CONVERSATION_PILOT_TOKEN!],
  });
}

export function localPilot(request: Request) {
  return (
    process.env.NODE_ENV !== 'production' &&
    ['localhost', '127.0.0.1', '[::1]'].includes(new URL(request.url).hostname)
  );
}

export async function pilotVisitor(request: Request): Promise<string | null> {
  if (!configured()) return null;
  if (localPilot(request))
    return request.headers.get('X-Visit-Token')?.slice(0, 100) || 'local';
  if (!process.env.CONVERSATION_INVITE_CODE) return null;
  const visitor = await inviteCookie().parse(request.headers.get('Cookie'));
  return typeof visitor === 'string' && visitor ? visitor : null;
}

export async function canAsk(request: Request) {
  return !!(await pilotVisitor(request));
}

export async function joinPilot(code: string) {
  const expected = process.env.CONVERSATION_INVITE_CODE;
  if (
    !configured() ||
    !expected ||
    Buffer.byteLength(expected) !== Buffer.byteLength(code) ||
    !timingSafeEqual(Buffer.from(expected), Buffer.from(code))
  )
    return null;
  return inviteCookie().serialize(randomUUID());
}
