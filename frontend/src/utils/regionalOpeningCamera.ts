import { LngLat, type Map as MapLibreMap } from 'maplibre-gl';
import type { Bounds } from './mapFraming';

type PreviewMap = HTMLElement & {
  previewer?: { url: string };
  easeMapTo(options: { duration: number }): Promise<MapLibreMap>;
};

// Preserve the original zoom and the visible edges of the extent. A large
// latitude shift can otherwise clip an edge even at the same numeric zoom.
function panWithinFrame(map: MapLibreMap, bounds: Bounds, target: number) {
  const [west, south, east, north] = bounds;
  const start = map.getCenter();
  const zoom = map.getZoom();
  const { clientWidth, clientHeight } = map.getCanvas();
  const visible = (p: LngLat) => {
    const xy = map.project(p);
    return (
      xy.x >= 2 &&
      xy.x <= clientWidth - 2 &&
      xy.y >= 2 &&
      xy.y <= clientHeight - 2 &&
      map.unproject(xy).distanceTo(p) < 10
    );
  };
  const points = [west, (west + east) / 2, east]
    .flatMap((lng) =>
      [south, (south + north) / 2, north].map((lat) => new LngLat(lng, lat))
    )
    .filter(visible);
  if (!points.length) return;
  // Test synchronously before the next paint. Try a smaller pan when the
  // footprint lies close to an edge, then fall back to the original camera.
  for (const fraction of [1, 0.5, 0.25]) {
    map.jumpTo({
      center: [start.lng, start.lat + fraction * (target - start.lat)],
      zoom,
    });
    if (points.every(visible)) return;
  }
  map.jumpTo({ center: start, zoom });
}

export function centerRegionalPreview(
  viewer: HTMLElement,
  url: string,
  latitude: number,
  bounds: Bounds,
  signal: AbortSignal
) {
  if (signal.aborted) return;
  const listeners = new AbortController();
  const stop = () => listeners.abort();
  signal.addEventListener('abort', stop, {
    once: true,
    signal: listeners.signal,
  });
  for (const event of ['pointerdown', 'wheel', 'keydown'])
    viewer.addEventListener(event, stop, {
      capture: true,
      passive: true,
      signal: listeners.signal,
    });
  let pending = false;
  viewer.addEventListener(
    'mapIdle',
    async (event) => {
      const element = event
        .composedPath()
        .find(
          (node) => node instanceof HTMLElement && node.localName === 'ogm-map'
        ) as PreviewMap | undefined;
      if (pending || element?.previewer?.url !== url) return;
      pending = true;
      try {
        const map = await element.easeMapTo({ duration: 0 });
        if (listeners.signal.aborted || element.previewer?.url !== url) return;
        // Allow the viewer to finish its regular fit before reading the opening zoom.
        const expected = map.cameraForBounds([
          [bounds[0], bounds[1]],
          [bounds[2], bounds[3]],
        ])?.center;
        if (
          !expected ||
          map.getCenter().distanceTo(LngLat.convert(expected)) > 100
        )
          return;
        stop();
        panWithinFrame(map, bounds, latitude);
      } catch {
        // The map can be removed while its idle event is being handled.
        stop();
      } finally {
        pending = false;
      }
    },
    { signal: listeners.signal }
  );
}
