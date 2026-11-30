import { it, expect, vi } from 'vitest';
import { LngLat } from 'maplibre-gl';
import { centerRegionalPreview } from '../../utils/regionalOpeningCamera';

function preview() {
  const viewer = document.createElement('div');
  const url = 'https://example.test/regions.pmtiles';
  let center = new LngLat(0, 0);
  const map = {
    getCenter: () => center,
    getZoom: () => 3,
    getCanvas: () => ({ clientWidth: 100, clientHeight: 100 }),
    project: (point: LngLat) => ({
      x: 50 + point.lng,
      y: 50 + center.lat - point.lat,
    }),
    unproject: ({ x, y }: { x: number; y: number }) =>
      new LngLat(x - 50, 50 + center.lat - y),
    cameraForBounds: vi.fn(() => ({ center })),
    jumpTo: vi.fn((options: { center: [number, number]; zoom: number }) => {
      center = LngLat.convert(options.center);
    }),
  };
  const el = Object.assign(document.createElement('ogm-map'), {
    previewer: { url },
    easeMapTo: vi.fn(async () => map),
  });
  viewer.append(el);
  centerRegionalPreview(
    viewer,
    url,
    20,
    [-40, -40, 40, 40],
    new AbortController().signal
  );
  const idle = () => el.dispatchEvent(new Event('mapIdle', { bubbles: true }));
  return { el, map, idle };
}

it('keeps fitted zoom and reduces the initial pan until both edges fit', async () => {
  const { idle, map } = preview();
  idle();
  await Promise.resolve();
  expect(map.getCenter().lat).toBe(5);
  expect(map.jumpTo.mock.calls.every(([camera]) => camera.zoom === 3)).toBe(
    true
  );
  const calls = map.jumpTo.mock.calls.length;
  idle();
  await Promise.resolve();
  expect(map.jumpTo).toHaveBeenCalledTimes(calls);
});

it('discards a pending adjustment when the user pans', async () => {
  const { el, idle, map } = preview();
  idle();
  el.dispatchEvent(new Event('pointerdown', { bubbles: true }));
  await Promise.resolve();
  expect(map.jumpTo).not.toHaveBeenCalled();
});

it('discards a pending adjustment when the map switches sources', async () => {
  const { el, idle, map } = preview();
  idle();
  Object.assign(el, {
    previewer: { url: 'https://example.test/other.pmtiles' },
  });
  await Promise.resolve();
  expect(map.jumpTo).not.toHaveBeenCalled();
});
