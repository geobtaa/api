import { MercatorCoordinate } from 'maplibre-gl';
import { VectorTile } from '@mapbox/vector-tile';
import type { Resource } from 'ogm-viewer/lib';
import { PbfReader } from 'pbf';
import { FetchSource, PMTiles, TileType, type Header } from 'pmtiles';
import {
  NEAR_GLOBAL_LONGITUDE_SPAN,
  validBounds,
  type Bounds,
} from './mapFraming';

// A world tile can omit generalized features. Use it only to tighten a
// clearly regional frame, and keep the full north/south archive extent.
const MAX_COMPACT_SPAN = 40;
const MAX_MERCATOR_LAT = 85.051129;

class PreviewSource extends FetchSource {
  override getBytes(
    offset: number,
    length: number,
    signal?: AbortSignal,
    etag?: string
  ) {
    if (length > 512 * 1024)
      throw new Error('Tile exceeds preview sampling budget');
    return super.getBytes(offset, length, signal, etag);
  }
}

function compactFootprint(
  data: ArrayBuffer,
  header: Header
): Bounds | undefined {
  if (data.byteLength > 1024 * 1024) return;
  const tile = new VectorTile(new PbfReader(new Uint8Array(data)));
  let west = Infinity,
    east = -Infinity,
    minY = Infinity,
    maxY = -Infinity,
    count = 0;
  for (const layer of Object.values(tile.layers)) {
    for (let i = 0; i < layer.length; i++) {
      const feature = layer.feature(i);
      const parts = feature.loadGeometry();
      if (parts.some((part) => part.length)) count++;
      for (const part of parts) {
        let previous: number | undefined;
        for (const point of part) {
          const raw = (point.x / layer.extent) * 360 - 180;
          // A line across the world must not collapse to two nearby endpoints.
          if (previous !== undefined && Math.abs(raw - previous) > 180) return;
          previous = raw;
          const lon = raw + 360 * Math.round((header.centerLon - raw) / 360);
          west = Math.min(west, lon);
          east = Math.max(east, lon);
          minY = Math.min(minY, point.y / layer.extent);
          maxY = Math.max(maxY, point.y / layer.extent);
          if (east - west > MAX_COMPACT_SPAN) return;
        }
      }
    }
  }
  const centerY = MercatorCoordinate.fromLngLat([
    header.centerLon,
    header.centerLat,
  ]).y;
  if (
    count < 3 ||
    header.centerLon < west ||
    header.centerLon > east ||
    centerY < minY ||
    centerY > maxY
  )
    return;
  const lonPad = Math.max(0.5, (east - west) * 0.1);
  const latPad = Math.max(0.5, (header.maxLat - header.minLat) * 0.1);
  return [
    west - lonPad,
    Math.max(-MAX_MERCATOR_LAT, header.minLat - latPad),
    east + lonPad,
    Math.min(MAX_MERCATOR_LAT, header.maxLat + latPad),
  ];
}

export async function pmtilesOpeningBounds(
  resource: Resource,
  deadline: number
): Promise<Bounds | undefined> {
  const request = resource.requestTransform?.(resource.url, 'tile');
  const archive = new PMTiles(
    new PreviewSource(
      resource.url,
      new Headers(request?.headers),
      request?.credentials === 'omit' ? undefined : request?.credentials
    )
  );
  const header = await archive.getHeader();
  const coverage = validBounds([
    header.minLon,
    header.minLat,
    header.maxLon,
    header.maxLat,
  ]);
  if (!coverage || coverage[2] - coverage[0] < NEAR_GLOBAL_LONGITUDE_SPAN) {
    return coverage;
  }

  const { centerLon, centerLat, centerZoom } = header;
  const [west, south, east, north] = coverage;
  const longitude = centerLon < west ? centerLon + 360 : centerLon;
  if (
    !Number.isFinite(centerLon) ||
    !Number.isFinite(centerLat) ||
    Math.abs(centerLon) > 180 ||
    Math.abs(centerLat) > MAX_MERCATOR_LAT ||
    longitude < west ||
    longitude > east ||
    centerLat < south ||
    centerLat > north ||
    (centerLon === 0 && centerLat === 0 && centerZoom === 0)
  )
    return coverage;

  const budget = Math.min(1000, deadline - performance.now() - 50);
  if (
    budget > 0 &&
    header.tileType === TileType.Mvt &&
    header.minZoom === 0 &&
    north - south <= MAX_COMPACT_SPAN
  ) {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    try {
      const tile = await Promise.race([
        archive.getZxy(0, 0, 0, controller.signal),
        new Promise<undefined>((resolve) => {
          timer = setTimeout(() => {
            controller.abort();
            resolve(undefined);
          }, budget);
        }),
      ]);
      const compact = tile && compactFootprint(tile.data, header);
      if (compact) return compact;
    } catch {
      // The suggested camera is usable even if the optional tile is not.
    } finally {
      clearTimeout(timer);
    }
  }

  // Fit a continental window to the available pixels. Symmetric Mercator
  // offsets keep the suggested latitude centered when MapLibre fits bounds.
  const y = MercatorCoordinate.fromLngLat([centerLon, centerLat]).y;
  const halfHeight = 1 / 10;
  const northY = Math.max(0, Math.min(1 - 2 * halfHeight, y - halfHeight));
  return [
    centerLon - 60,
    new MercatorCoordinate(0, northY + 2 * halfHeight).toLngLat().lat,
    centerLon + 60,
    new MercatorCoordinate(0, northY).toLngLat().lat,
  ];
}
