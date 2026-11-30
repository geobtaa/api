import { afterEach, describe, it, expect, vi } from 'vitest';
import { LngLatBounds } from 'maplibre-gl';
import type { OgmRecord, Resource } from 'ogm-viewer/lib';
import {
  geojsonFramingBounds,
  unionFramingBounds,
  frameViewerRecord,
} from '../../utils/mapFraming';
const polygon = (west: number, east: number, south = 0, north = 1) => ({
  type: 'Polygon',
  coordinates: [
    [
      [west, south],
      [east, south],
      [east, north],
      [west, north],
      [west, south],
    ],
  ],
});
const collection = (...geometries: unknown[]) => ({
  type: 'FeatureCollection',
  features: geometries.map((geometry) => ({ type: 'Feature', geometry })),
});
const source = (data: unknown) =>
  ({
    kind: 'openindexmap',
    getData: vi.fn().mockResolvedValue(data),
  }) as unknown as Resource;
const record = (bounds?: [number, number, number, number]) =>
  ({
    json: {
      id: 'unchanged',
      gbl_mdVersion_s: 'Aardvark',
      dct_title_s: 'Fixture',
      gbl_resourceClass_sm: ['Maps'],
      dct_accessRights_s: 'Public',
    },
    getBounds: () => (bounds ? new LngLatBounds(bounds) : undefined),
    getGeometry: () => polygon(-180, 180),
  }) as unknown as OgmRecord;
describe('shared data-informed framing', () => {
  it('frames a dateline crossing narrowly', () => {
    expect(geojsonFramingBounds(polygon(179, -179))).toEqual([179, 0, 181, 1]);
  });
  it('preserves explicit global geometry', () => {
    expect(geojsonFramingBounds(polygon(-180, 180, -90, 90))).toEqual([
      -180, -90, 180, 90,
    ]);
  });
  it('preserves North American and Pacific coverage in a single wrapped extent', () => {
    expect(
      geojsonFramingBounds(
        collection(
          polygon(134, 135, -15, -14),
          polygon(-180, -179, 50, 51),
          polygon(-53, -52, 83, 84)
        )
      )
    ).toEqual([134, -15, 308, 84]);
  });
  it('keeps lines, points and holes in the framing calculation', () => {
    expect(
      geojsonFramingBounds(
        collection(
          { type: 'Point', coordinates: [-100, 40] },
          {
            type: 'LineString',
            coordinates: [
              [-110, 30],
              [-90, 50],
            ],
          },
          polygon(-105, -95, 35, 45)
        )
      )
    ).toEqual([-110, 30, -90, 50]);
  });
  it('rejects empty and invalid data', () => {
    expect(geojsonFramingBounds(collection())).toBeUndefined();
    expect(
      geojsonFramingBounds({ type: 'Point', coordinates: [0, 100] })
    ).toBeUndefined();
  });
  it('unions overlapping longitude intervals without dropping covered space', () => {
    expect(
      unionFramingBounds([
        [-170, 0, 0, 10],
        [-10, 0, 160, 20],
      ])
    ).toEqual([-170, 0, 160, 20]);
  });
  it('preserves useful bounds created by the actual viewer bundle', async () => {
    const { OgmRecord: ViewerRecord } = await import('ogm-viewer/lib');
    const r = new ViewerRecord({
      ...record().json,
      dcat_bbox: 'ENVELOPE(-100,-80,50,30)',
    });
    const s = source(collection(polygon(134, 135)));
    expect(await frameViewerRecord(r, [s])).toBe(r);
    expect(
      (s as unknown as { getData: unknown }).getData
    ).not.toHaveBeenCalled();
  });
  it('leaves useful record bounds alone', async () => {
    const r = record([-100, 30, -80, 50]),
      s = source(collection(polygon(134, 135)));
    expect(await frameViewerRecord(r, [s])).toBe(r);
    expect(
      (s as unknown as { getData: unknown }).getData
    ).not.toHaveBeenCalled();
  });
  it('changes the camera accessor without changing metadata or coverage', async () => {
    const r = record([-180, -15, 180, 84]);
    const framed = await frameViewerRecord(r, [
      source(collection(polygon(134, 135), polygon(-53, -52))),
    ]);
    expect(framed.getBounds().toArray()).toEqual([
      [134, 0],
      [308, 1],
    ]);
    expect(framed.json).toBe(r.json);
    expect(framed.getGeometry()).toEqual(r.getGeometry());
    expect(r.getBounds().getWest()).toBe(-180);
  });
  it('uses source bounds when metadata is missing', async () => {
    const framed = await frameViewerRecord(record(), [
      {
        kind: 'tilejson',
        getReportedBounds: async () => [-110, 30, -90, 50],
      } as unknown as Resource,
    ]);
    expect(framed.getBounds().toArray()).toEqual([
      [-110, 30],
      [-90, 50],
    ]);
  });
  it('keeps the fallback when any source fails', async () => {
    const r = record([-180, -90, 180, 90]);
    expect(
      await frameViewerRecord(r, [
        source(collection(polygon(-100, -90))),
        {
          kind: 'wms',
          getReportedBounds: async () => {
            throw Error('unavailable');
          },
        } as unknown as Resource,
      ])
    ).toBe(r);
  });
  it('bounds initial waiting time when a source never responds', async () => {
    vi.useFakeTimers();
    try {
      const r = record();
      const result = frameViewerRecord(r, [
        {
          kind: 'wms',
          getReportedBounds: () => new Promise(() => {}),
        } as unknown as Resource,
      ]);
      await vi.advanceTimersByTimeAsync(5000);
      expect(await result).toBe(r);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('PMTiles preview framing', () => {
  afterEach(() => vi.unstubAllGlobals());

  // PMTiles v3 header followed by an empty, uncompressed root directory.
  function archive(
    west: number,
    east: number,
    lng: number,
    lat: number,
    zoom: number
  ) {
    const bytes = new Uint8Array(128);
    bytes.set(new TextEncoder().encode('PMTiles'));
    const header = new DataView(bytes.buffer);
    header.setUint8(7, 3);
    header.setBigUint64(8, 127n, true);
    header.setBigUint64(16, 1n, true);
    header.setUint8(97, 1);
    for (const [offset, value] of [
      [102, west],
      [106, -15],
      [110, east],
      [114, 77],
      [119, lng],
      [123, lat],
    ]) {
      header.setInt32(offset, Math.round(value * 1e7), true);
    }
    header.setUint8(118, zoom);
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(bytes, { status: 206 }))
    );
    return {
      kind: 'pmtiles',
      url: 'https://example.test/map.pmtiles',
      id: 'tiles',
    } as Resource;
  }

  it('opens the airport archive at continental scale using one header read', async () => {
    const r = record([-177.381, -14.332, 174.114, 76.533]);
    const framed = await frameViewerRecord(r, [
      archive(-177.381, 174.114, -84.375, 36.46603, 5),
    ]);
    const b = framed.getBounds();
    expect(b.getCenter().lng).toBeCloseTo(-84.375);
    expect(b.getEast() - b.getWest()).toBeCloseTo(120);
    expect(b.contains([-124, 48])).toBe(true);
    expect(b.contains([-67, 45])).toBe(true);
    expect(framed.getGeometry()).toEqual(r.getGeometry());
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it.each([
    [-122, -67, -100, 40, 8], // regional archive
    [-180, 180, 0, 0, 0], // placeholder camera
    [-180, 180, 45, -75, 5], // latitude outside coverage
  ])(
    'retains source coverage for bounds %s to %s and center %s,%s at zoom %s',
    async (w, e, x, y, z) => {
      const framed = await frameViewerRecord(record(), [
        archive(w, e, x, y, z),
      ]);
      expect(framed.getBounds().toArray()).toEqual([
        [w, -15],
        [e, 77],
      ]);
    }
  );

  it('uses combined source coverage when a record has several map previews', async () => {
    const s = archive(-180, 180, -84, 36, 5);
    const tiles = {
      ...s,
      getReportedBounds: async () => [-180, -15, 180, 77],
    } as unknown as Resource;
    const framed = await frameViewerRecord(record(), [
      tiles,
      source(collection(polygon(134, 135, 40, 45))),
    ]);
    expect(framed.getBounds().toArray()).toEqual([
      [-180, -15],
      [180, 77],
    ]);
    expect(fetch).not.toHaveBeenCalled();
  });

  it('frames a Pacific center across the dateline', async () => {
    const framed = await frameViewerRecord(record(), [
      archive(-180, 180, 175, 30, 7),
    ]);
    expect(framed.getBounds().getWest()).toBeCloseTo(115);
    expect(framed.getBounds().getEast()).toBeCloseTo(235);
  });
});
