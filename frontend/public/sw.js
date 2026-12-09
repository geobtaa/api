self.addEventListener("install", (event) => {
  event.waitUntil(self.skipWaiting());
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const cacheNames = await caches.keys();
      await Promise.all(
        cacheNames.map((cacheName) => caches.delete(cacheName)),
      );
      await self.clients.claim();
    })(),
  );
});

// Match public HTML routes only. Some routes under /search and /resources
// return JSON, images or downloads even when opened directly in a tab.
const PUBLIC_PAGE =
  /^\/(?:about|bookmarks|feedback|help|map|mirador|ogm-viewer|search|(?:catalog|resources)\/[^/]+)?\/?$/;
const NAVIGATION_TIMEOUT_MS = 8000;

function unreachablePage() {
  return new Response(
    `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Connection problem · Big Ten Academic Alliance Geoportal</title>
  <style>
    body { margin: 12vh auto; max-width: 36rem; padding: 0 1.5rem; font: 1.125rem/1.5 system-ui, sans-serif; color: #17324d; }
    h1 { line-height: 1.2; }
    button { font: inherit; padding: .5rem 1rem; cursor: pointer; }
  </style>
</head>
<body>
  <main>
    <p>Big Ten Academic Alliance Geoportal</p>
    <h1>We couldn’t reach the Geoportal from this network.</h1>
    <p>Check your connection or try again in a moment.</p>
    <button type="button" onclick="location.reload()">Try again</button>
  </main>
</body>
</html>`,
    {
      status: 503,
      headers: {
        "Content-Type": "text/html; charset=utf-8",
        "Cache-Control": "no-store",
      },
    },
  );
}

async function navigate(request) {
  const controller = new AbortController();
  const abort = () => controller.abort();
  const timeout = setTimeout(abort, NAVIGATION_TIMEOUT_MS);
  request.signal.addEventListener("abort", abort, { once: true });
  try {
    if (request.signal.aborted) controller.abort();
    return await fetch(request, { signal: controller.signal });
  } catch {
    return unreachablePage();
  } finally {
    clearTimeout(timeout);
    request.signal.removeEventListener("abort", abort);
  }
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET" || request.mode !== "navigate") return;

  const url = new URL(request.url);
  if (url.origin === self.location.origin && PUBLIC_PAGE.test(url.pathname)) {
    event.respondWith(navigate(request));
  }
});
