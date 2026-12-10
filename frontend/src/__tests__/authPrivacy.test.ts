// @vitest-environment node
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import { expect, it, vi } from 'vitest';

it('redacts access log URLs and suppresses authentication tracing', () => {
  let formatter: (req: { originalUrl: string }) => string = () => '';
  const httpOptions: {
    ignoreIncomingRequestHook?: (req: { url: string }) => boolean;
  } = {};
  const capture = vi.fn();
  const modules: Record<string, unknown> = {
    '@appsignal/nodejs': {
      Appsignal: class {
        constructor(options: unknown) {
          capture(options);
        }
      },
    },
    '@opentelemetry/instrumentation-http': {
      HttpInstrumentation: class {
        constructor(options: object) {
          Object.assign(httpOptions, options);
        }
      },
    },
    'opentelemetry-instrumentation-remix': { RemixInstrumentation: class {} },
    morgan: {
      token: (_name: string, callback: typeof formatter) => {
        formatter = callback;
      },
    },
  };
  vm.runInNewContext(readFileSync('appsignal.cjs', 'utf8'), {
    require: (name: string) => modules[name],
    process: { env: {} },
  });
  expect(formatter({ originalUrl: '/auth/invite?token=secret' })).toBe(
    '/auth/invite'
  );
  expect(
    httpOptions.ignoreIncomingRequestHook?.({
      url: '/auth/cilogon/callback?code=secret',
    })
  ).toBe(true);
  expect(
    httpOptions.ignoreIncomingRequestHook?.({ url: '/api/v1/auth/session' })
  ).toBe(true);
  expect(httpOptions.ignoreIncomingRequestHook?.({ url: '/search' })).toBe(
    false
  );
  expect(capture.mock.calls[0][0].filterParameters).toEqual(
    expect.arrayContaining(['code', 'token', 'client_secret'])
  );
  expect(capture.mock.calls[0][0].sendSessionData).toBe(false);
});
