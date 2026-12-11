importScripts("/offline-brand.js");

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
// Generous enough that a slow but healthy server render is not mistaken for an outage.
const NAVIGATION_TIMEOUT_MS = 15000;

function unreachablePage() {
  return new Response(
    `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Temporarily unavailable · Big Ten Academic Alliance Geoportal</title>
  <style>
    * { box-sizing: border-box; }
    :root { --brand: #003c5b; font-family: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }
    body { margin: 0; color: #111827; background: #f9fafb; }
    header { background: var(--brand); color: white; }
    .masthead, main { max-width: 76rem; margin: auto; padding-inline: clamp(1rem, 4vw, 2rem); }
    .masthead { display: flex; align-items: center; gap: .75rem; padding-block: 1rem; }
    .masthead img { height: 3rem; width: auto; }
    .masthead span { border-left: 1px solid #ffffffa6; padding-left: .75rem; font: 600 1.5rem "Work Sans", system-ui, sans-serif; }
    main { padding-block: clamp(2rem, 5vw, 4rem); }
    .backdrop { background: linear-gradient(var(--brand) 5rem, transparent 5rem); }
    .panel { display: grid; grid-template-columns: minmax(0, 1.2fr) minmax(0, 1fr); min-height: 22rem;
      background: white; border: 1px solid #e5e7eb; box-shadow: 0 2px 5px #0b294212; }
    .message { align-self: center; padding: clamp(1.5rem, 4.5vw, 3.5rem); }
    h1 { margin: 0; max-width: 15ch; font-size: clamp(2rem, 4vw, 3rem); line-height: 1.1; letter-spacing: -.03em; }
    p { margin: 1.25rem 0 1.75rem; color: #374151; font-size: 1.125rem; line-height: 1.6; }
    button { min-height: 44px; border: 0; padding: .65rem 1.25rem; background: var(--brand); color: white;
      font: inherit; font-weight: 600; cursor: pointer; }
    button:hover { background: #002f47; }
    button:focus-visible { outline: 3px solid #2563eb; outline-offset: 3px; }
    .map { background: linear-gradient(#003c5b88, #003c5bb3), url("${OFFLINE_MAP}") center / cover; }
    @media (max-width: 42rem) {
      .panel { grid-template-columns: 1fr; }
      .map { height: 8rem; }
      .masthead img { height: 2.5rem; }
    }
  </style>
</head>
<body>
  <header><div class="masthead">
    <img src="${OFFLINE_LOGO}" alt="Big Ten Academic Alliance">
    <span>Geoportal</span>
  </div></header>
  <div class="backdrop">
  <main>
    <div class="panel">
      <div class="message">
        <h1>We’ll be back soon.</h1>
        <p>The Geoportal is temporarily unavailable. Sorry for the inconvenience.</p>
        <button type="button" onclick="location.reload()">Try again</button>
      </div>
      <div class="map" aria-hidden="true"></div>
    </div>
  </main>
  </div>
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
