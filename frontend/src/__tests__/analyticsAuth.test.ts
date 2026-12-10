// @vitest-environment node
import manifest from '../../private-analytics-reports/manifest.json';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { serverFetch } from '../../app/lib/server-api';
import {
  requireAnalyticsSession,
  safeNext,
} from '../../app/lib/analytics-auth.server';
import { loader as reportLoader } from '../../app/routes/analytics';
import { loader as downloadLoader } from '../../app/routes/analytics.download';

vi.mock('../../app/lib/server-api', () => ({ serverFetch: vi.fn() }));
const fetchMock = vi.mocked(serverFetch);
const request = (path = '/analytics') =>
  new Request('https://example.org' + path, {
    headers: { Cookie: 'btaa_analytics_session=test' },
  });
const args = (path: string, params = {}) => ({
  request: request(path),
  params,
  context: {},
  url: new URL('https://example.org/analytics'),
  pattern: '/analytics',
});
beforeEach(() => {
  fetchMock.mockReset();
  vi.unstubAllEnvs();
});

describe('analytics access boundaries', () => {
  it('protects report HTML/data and archive downloads before returning anything', async () => {
    fetchMock.mockImplementation(async () => new Response('', { status: 401 }));
    for (const run of [
      () => reportLoader(args('/analytics/content')),
      () =>
        downloadLoader(
          args('/analytics-reports/manifest.json', { '*': 'manifest.json' })
        ),
    ]) {
      try {
        await run();
        throw new Error('Expected redirect');
      } catch (error) {
        expect(error).toBeInstanceOf(Response);
        const response = error as Response;
        expect(response.status).toBe(302);
        expect(response.headers.get('Location')).toMatch(/^\/analytics\/login/);
        expect(response.headers.get('Cache-Control')).toBe('private, no-store');
      }
    }
  });
  it('fails closed if the auth service is unavailable', async () => {
    fetchMock.mockImplementation(() => {
      throw new Error('offline');
    });
    let failure: unknown;
    try {
      await requireAnalyticsSession(request());
    } catch (error) {
      failure = error;
    }
    expect(failure).toBeInstanceOf(Response);
    expect((failure as Response).status).toBe(503);
  });
  it('forwards session cookies and returns authenticated snapshot data without caching', async () => {
    fetchMock.mockResolvedValue(
      Response.json({ authenticated: true, permissions: ['analytics:view'] })
    );
    const result = await reportLoader(args('/analytics'));
    expect(fetchMock).toHaveBeenCalledWith(
      '/auth/session',
      expect.objectContaining({
        headers: { Cookie: 'btaa_analytics_session=test' },
        cache: 'no-store',
      })
    );
    expect(result).toHaveProperty('data.snapshot');
  });
  it('rejects archive traversal even with a valid session', async () => {
    fetchMock.mockImplementation(async () =>
      Response.json({ authenticated: true, permissions: ['analytics:view'] })
    );
    await expect(
      downloadLoader(
        args('/analytics-reports/private', { '*': '../package.json' })
      )
    ).rejects.toMatchObject({ status: 404 });
  });
  it('serves private archives only after authentication, with no-store headers', async () => {
    fetchMock.mockResolvedValue(
      Response.json({ authenticated: true, permissions: ['analytics:view'] })
    );
    const response = await downloadLoader(
      args('/analytics-reports/manifest.json', { '*': 'manifest.json' })
    );
    expect(response.headers.get('Cache-Control')).toBe('private, no-store');
    expect(response.headers.get('Content-Disposition')).toContain('attachment');
    expect(await response.json()).toHaveProperty('periods');
  });
  it('protects evidence downloads and serves the exact authenticated packet', async () => {
    const entry = manifest.periods[0];
    const resource = `${entry.id}/${entry.revision}/evidence-${entry.evidence.checksum}.json`;
    fetchMock.mockResolvedValue(new Response('', { status: 401 }));
    await expect(
      downloadLoader(args(`/analytics-reports/${resource}`, { '*': resource }))
    ).rejects.toMatchObject({ status: 302 });
    fetchMock.mockImplementation(async () =>
      Response.json({ authenticated: true, permissions: ['analytics:view'] })
    );
    const response = await downloadLoader(
      args(`/analytics-reports/${resource}`, { '*': resource })
    );
    expect(response.headers.get('Cache-Control')).toBe('private, no-store');
    expect(await response.json()).toMatchObject({
      reportRevision: entry.revision,
      evidenceChecksum: entry.evidence.checksum,
    });
    await expect(
      downloadLoader(
        args('/analytics-reports/private', {
          '*': `${entry.id}/${entry.revision}/receipts.json`,
        })
      )
    ).rejects.toMatchObject({ status: 404 });
  });
  it('does not accept open redirects', () => {
    for (const path of [
      'https://evil.example',
      '//evil.example',
      '/analytics/../../secret',
      '/analytics/\\evil.example',
      '/analytics/login',
    ])
      expect(safeNext(path)).toBe('/analytics');
    expect(safeNext('/analytics/content?month=2026-09')).toBe(
      '/analytics/content?month=2026-09'
    );
  });
  it('denies an authenticated user without analytics permission', async () => {
    fetchMock.mockResolvedValue(
      Response.json({ authenticated: true, permissions: [] })
    );
    await expect(requireAnalyticsSession(request())).rejects.toMatchObject({
      status: 403,
    });
  });
  it('preserves download return destinations', () => {
    expect(safeNext('/analytics-reports/manifest.json')).toBe(
      '/analytics-reports/manifest.json'
    );
  });
});
