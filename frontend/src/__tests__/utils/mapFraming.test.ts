import { afterEach, describe, it, expect, vi } from 'vitest';
import { PMTiles, TileType } from 'pmtiles';
import { PbfWriter } from 'pbf';
import { LngLatBounds, MercatorCoordinate } from 'maplibre-gl';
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
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  // PMTiles v3 header followed by an empty, uncompressed root directory.
  function archive(
    west: number,
    east: number,
    lng: number,
    lat: number,
    zoom: number,
    south = -15,
    north = 77,
    requestTransform?: Resource['requestTransform']
  ) {
    const bytes = new Uint8Array(128);
    bytes.set(new TextEncoder().encode('PMTiles'));
    const header = new DataView(bytes.buffer);
    header.setUint8(7, 3);
    header.setBigUint64(8, 127n, true);
    header.setBigUint64(16, 1n, true);
    header.setUint8(97, 1);
    header.setUint8(99, TileType.Mvt);
    for (const [offset, value] of [
      [102, west],
      [106, south],
      [110, east],
      [114, north],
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
      requestTransform,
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

  it('uses the transformed tile URL and headers for optional archive reads', async () => {
    const url = 'https://proxy.example.test/airports.pmtiles';
    const transform = vi.fn(() => ({
      url,
      headers: { 'X-Preview': 'archive' },
      credentials: 'include' as const,
    }));
    const tiles = archive(-179, 179, -84, 36, 5, -15, 77, transform);
    await frameViewerRecord(record(), [tiles]);
    expect(transform).toHaveBeenCalledWith(tiles.url, 'tile');
    const [target, init] = vi.mocked(fetch).mock.calls[0];
    expect(target).toBe(url);
    expect(init?.credentials).toBe('include');
    expect(new Headers(init?.headers).get('X-Preview')).toBe('archive');
  });

  it('preserves the catalog camera when the optional read cannot omit credentials', async () => {
    const tiles = archive(-179, 179, -84, 36, 5, -15, 77, () => ({
      credentials: 'omit',
    }));
    const r = record([-179, -15, 179, 77]);
    expect(await frameViewerRecord(r, [tiles])).toBe(r);
    expect(fetch).not.toHaveBeenCalled();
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

  function sampleFeatures(features: number[][]) {
    const tile = new PbfWriter();
    tile.writeMessage(
      3,
      (_, layer) => {
        layer.writeStringField(1, 'sample');
        layer.writeVarintField(15, 2);
        for (const coordinates of features) {
          layer.writeMessage(
            2,
            ([x, y, width, height], feature) => {
              const geometry = [9, 2 * x, 2 * y]; // MoveTo
              if (height) {
                // Three LineTo segments around a clockwise rectangle, then ClosePath.
                geometry.push(
                  26,
                  2 * width,
                  0,
                  0,
                  2 * height,
                  2 * width - 1,
                  0,
                  15
                );
              } else if (width) geometry.push(10, 2 * width, 0);
              feature.writeVarintField(3, height ? 3 : width ? 2 : 1);
              feature.writePackedVarint(4, geometry);
            },
            coordinates
          );
        }
      },
      undefined
    );
    return { data: new Uint8Array(tile.finish()).buffer };
  }

  it('centers a dense regional polygon sample without shrinking its opening bounds', async () => {
    const box: [number, number, number, number] = [20, 15, 160, 80];
    const r = record(box);
    const center = vi.fn();
    vi.spyOn(PMTiles.prototype, 'getZxy').mockResolvedValue(
      sampleFeatures(
        Array.from({ length: 125 }, (_, i) => [2300 + i * 12, 1400, 12, 450])
      )
    );
    const archiveSource = archive(20, 160, 100, 40, 3, 15, 80);
    expect(await frameViewerRecord(r, [archiveSource], center)).toBe(r);
    expect(center).toHaveBeenCalledOnce();
    const [lat, bounds, url] = center.mock.calls[0];
    expect(lat).toBeGreaterThan(15);
    expect(lat).toBeLessThan(50);
    expect(bounds).toEqual(box);
    expect(url).toBe(archiveSource.url);
  });

  it('keeps the original camera for regional samples with mixed geometry', async () => {
    const r = record([20, 15, 160, 80]);
    const center = vi.fn();
    vi.spyOn(PMTiles.prototype, 'getZxy').mockResolvedValue(
      sampleFeatures([
        [2300, 1400, 1500, 450],
        [2900, 1200],
      ])
    );
    expect(
      await frameViewerRecord(r, [archive(20, 160, 100, 40, 3, 15, 80)], center)
    ).toBe(r);
    expect(center).not.toHaveBeenCalled();
  });

  it('widens and recenters a broad layer when connected features cover the continental window', async () => {
    // Three overlapping longitude intervals cross the date line, near 100°E.
    vi.spyOn(PMTiles.prototype, 'getZxy').mockResolvedValue(
      sampleFeatures([
        [2320, 500, 800],
        [3040, 1200, 780],
        [3750, 2000, 410],
      ])
    );
    const framed = await frameViewerRecord(record(), [
      archive(-180, 180, 105, 21, 8, -7, 82),
    ]);
    const bounds = framed.getBounds();
    expect(bounds.getWest()).toBeCloseTo((2320 / 4096) * 360 - 183);
    expect(bounds.getEast()).toBeCloseTo((4160 / 4096) * 360 - 177);
    expect(bounds.getSouth()).toBe(-9);
    expect(bounds.getNorth()).toBe(84);
  });

  it('uses polygon area to shift a broad polar frame toward the mainland', async () => {
    const islands = Array.from({ length: 150 }, (_, i) => [
      2350 + i * 10,
      450,
      2,
      2,
    ]);
    vi.spyOn(PMTiles.prototype, 'getZxy').mockResolvedValue(
      sampleFeatures([[2300, 1400, 1600, 450], ...islands])
    );
    const framed = await frameViewerRecord(record(), [
      archive(-180, 180, 100, 40, 5, 15, 83),
    ]);
    const b = framed.getBounds();
    // Numerous tiny islands contribute little area and do not trigger the closer zoom.
    expect(b.getEast() - b.getWest()).toBeCloseTo((1600 / 4096) * 360 + 6);
    const y =
      (MercatorCoordinate.fromLngLat(b.getNorthEast()).y +
        MercatorCoordinate.fromLngLat(b.getSouthWest()).y) /
      2;
    expect(new MercatorCoordinate(0, y).toLngLat().lat).toBeLessThan(50);
  });

  it('frames closely spaced districts more tightly than the same undivided footprint', async () => {
    const sample = vi.spyOn(PMTiles.prototype, 'getZxy');
    const bounds = async (features: number[][]) => {
      sample.mockResolvedValue(sampleFeatures(features));
      const framed = await frameViewerRecord(record(), [
        archive(-180, 180, 100, 40, 5, 15, 83),
      ]);
      return framed.getBounds();
    };
    const whole = await bounds([[2300, 1400, 1536, 450]]);
    const districts = await bounds(
      Array.from({ length: 128 }, (_, i) => [2300 + i * 12, 1400, 12, 450])
    );
    expect(districts.getEast() - districts.getWest()).toBeCloseTo(
      0.75 * (whole.getEast() - whole.getWest())
    );
    expect(districts.getCenter().lng).toBeCloseTo(whole.getCenter().lng);
  });

  it.each([
    {
      name: 'isolated points',
      features: [
        [2320, 500],
        [3050, 1200],
        [4160, 2000],
      ],
    },
    {
      name: 'disconnected lines',
      features: [
        [2320, 500, 260],
        [3010, 1200, 260],
        [3900, 2000, 260],
      ],
    },
    {
      name: 'overlapping copies of one narrow line',
      features: [
        [2320, 500, 700],
        [2320, 1200, 700],
        [4000, 2000, 160],
      ],
    },
    {
      name: 'more than a hemisphere',
      features: [
        [1500, 500, 800],
        [2250, 1200, 900],
        [3090, 2000, 1010],
      ],
    },
  ])(
    'keeps the publisher camera for a broad envelope of $name',
    async ({ features }) => {
      vi.spyOn(PMTiles.prototype, 'getZxy').mockResolvedValue(
        sampleFeatures(features)
      );
      const framed = await frameViewerRecord(record(), [
        archive(-180, 180, 105, 21, 8, -7, 82),
      ]);
      expect(framed.getBounds().getWest()).toBeCloseTo(45);
      expect(framed.getBounds().getEast()).toBeCloseTo(165);
    }
  );

  it('fits a compact date-line sample around the hint while preserving the archive latitude span', async () => {
    vi.spyOn(PMTiles.prototype, 'getZxy').mockResolvedValue(
      sampleFeatures([
        [3950, 2400],
        [4088, 2548],
        [42, 2690],
      ])
    );
    const framed = await frameViewerRecord(record(), [
      archive(-180, 180, 174, -40, 10, -53, -29),
    ]);
    const b = framed.getBounds();
    expect(b.getWest()).toBeGreaterThan(155);
    expect(b.getEast()).toBeGreaterThan(180);
    expect(b.getEast() - b.getWest()).toBeLessThan(24);
    expect(b.getNorth()).toBeGreaterThan(-29);
    expect(b.getSouth()).toBeLessThan(-53);
  });

  it.each(
    [
      [
        [3950, 2400],
        [42, 2690],
      ], // sparse
      [
        [500, 2400],
        [600, 2500],
        [800, 2690],
      ], // far from the publisher center
      [
        [1300, 2400],
        [4000, 2500],
        [42, 2690],
      ], // dispersed
    ].map((points) => ({ points }))
  )(
    'keeps the continental view for an inconclusive sample $points',
    async ({ points }) => {
      vi.spyOn(PMTiles.prototype, 'getZxy').mockResolvedValue(
        sampleFeatures(points)
      );
      const framed = await frameViewerRecord(record(), [
        archive(-180, 180, 174, -40, 10, -53, -29),
      ]);
      expect(
        framed.getBounds().getEast() - framed.getBounds().getWest()
      ).toBeCloseTo(120);
    }
  );
  it('keeps the suggested view when the optional world tile fails', async () => {
    vi.spyOn(PMTiles.prototype, 'getZxy').mockRejectedValue(
      new Error('Tile unavailable')
    );
    const framed = await frameViewerRecord(record(), [
      archive(-180, 180, 174, -40, 10, -53, -29),
    ]);
    expect(framed.getBounds().getCenter().lng).toBeCloseTo(174);
    expect(
      framed.getBounds().getEast() - framed.getBounds().getWest()
    ).toBeCloseTo(120);
  });

  it('returns the continental frame when the optional tile times out', async () => {
    vi.useFakeTimers();
    try {
      const read = vi
        .spyOn(PMTiles.prototype, 'getZxy')
        .mockImplementation(() => new Promise(() => {}));
      const result = frameViewerRecord(record(), [
        archive(-180, 180, 174, -40, 10, -53, -29),
      ]);
      await vi.waitFor(() => expect(read).toHaveBeenCalledOnce());
      await vi.advanceTimersByTimeAsync(1001);
      expect((await result).getBounds().getCenter().lng).toBeCloseTo(174);
      expect(read.mock.calls[0][3]?.aborted).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it('frames a Pacific center across the dateline', async () => {
    const framed = await frameViewerRecord(record(), [
      archive(-180, 180, 175, 30, 7),
    ]);
    expect(framed.getBounds().getWest()).toBeCloseTo(115);
    expect(framed.getBounds().getEast()).toBeCloseTo(235);
  });
});
