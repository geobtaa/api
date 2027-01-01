import type { ActionFunctionArgs } from 'react-router';
import { pilotVisitor } from '../lib/conversation.server';
import { copyBrowserContextHeaders } from '../lib/search-headers.server';
import { serverFetchWithTheme } from '../lib/server-api';

export async function action({ request }: ActionFunctionArgs) {
  const url = new URL(request.url);
  const visitor = await pilotVisitor(request);
  const privateHeaders = new Headers({
    'Cache-Control': 'private, no-store',
    'Content-Type': 'application/json',
  });
  const error = (status: number) =>
    new Response('{}', { status, headers: privateHeaders });
  if (
    !visitor ||
    request.method !== 'POST' ||
    request.headers.get('origin') !== url.origin
  )
    return error(403);
  if (!request.headers.get('content-type')?.startsWith('application/json'))
    return error(415);
  const body = await request.text();
  if (body.length > 40000) return error(413);
  const context = new Headers(request.headers);
  context.delete('authorization');
  context.delete('x-api-key');
  const headers = copyBrowserContextHeaders(context, url);
  if (request.headers.get('accept')?.includes('text/event-stream'))
    headers.set('accept', 'text/event-stream');
  headers.set('content-type', 'application/json');
  headers.set('x-conversation-token', process.env.CONVERSATION_PILOT_TOKEN!);
  headers.set('x-conversation-visitor', visitor);
  try {
    const upstream = await serverFetchWithTheme(
      request,
      '/search/conversation',
      {
        method: 'POST',
        body,
        headers,
        signal: request.signal,
        cache: 'no-store',
      }
    );
    if (upstream.headers.get('content-type')?.includes('text/event-stream'))
      privateHeaders.set('content-type', 'text/event-stream');
    if (upstream.headers.has('x-turnstile-required'))
      privateHeaders.set('x-turnstile-required', 'true');
    return new Response(
      upstream.ok || upstream.status === 429 ? upstream.body : '{}',
      { status: upstream.status, headers: privateHeaders }
    );
  } catch {
    return error(503);
  }
}
