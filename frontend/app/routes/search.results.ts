import { copyBrowserContextHeaders } from '../lib/search-headers.server';
import type { LoaderFunctionArgs } from 'react-router';
import { serverFetchWithTheme } from '../lib/server-api';
import { SEARCH_RESULTS_PER_PAGE } from '../../src/constants/search';

// Minimal Node-ish env typing without pulling in @types/node.
declare const process: { env: Record<string, string | undefined> };

const FORWARDED_RESPONSE_HEADERS = [
  'cache-control',
  'content-type',
  'etag',
  'last-modified',
  'server-timing',
  'vary',
  'x-cache',
  'x-robots-tag',
  'x-search-semantic-cache',
  'x-turnstile-required',
] as const;

function copyUpstreamHeaders(source: Headers): Headers {
  const headers = new Headers();

  FORWARDED_RESPONSE_HEADERS.forEach((name) => {
    const value = source.get(name);
    if (value) headers.set(name, value);
  });

  if (!headers.has('content-type')) {
    headers.set('content-type', 'application/json; charset=utf-8');
  }
  // Only the backend knows the current index generation and matching stage.
  headers.set('cache-control', 'private, no-store');

  return headers;
}

/**
 * Browser-facing search data proxy.
 *
 * The browser requests /search/results?... after the shell renders. This loader
 * calls the upstream /api/v1/search endpoint with the server-only API key while
 * preserving the exact JSON payload shape returned by the backend.
 */
export async function loader({ request }: LoaderFunctionArgs) {
  const url = new URL(request.url);
  const upstreamPath = '/search';
  const upstreamUrl = new URL(upstreamPath, 'http://placeholder');

  url.searchParams.forEach((value, key) => {
    upstreamUrl.searchParams.append(key, value);
  });
  upstreamUrl.searchParams.set('per_page', String(SEARCH_RESULTS_PER_PAGE));

  try {
    const pathAndQuery = `${upstreamPath}${upstreamUrl.search}`;
    const upstreamResponse = await serverFetchWithTheme(request, pathAndQuery, {
      headers: copyBrowserContextHeaders(request.headers, url),
    });

    return new Response(upstreamResponse.body, {
      status: upstreamResponse.status,
      headers: copyUpstreamHeaders(upstreamResponse.headers),
    });
  } catch (error) {
    console.error('Search results proxy error:', error);
    if (error instanceof Response) {
      return error;
    }
    return new Response('Failed to fetch search results', { status: 500 });
  }
}
