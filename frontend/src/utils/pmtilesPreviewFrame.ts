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

// The sample establishes longitude coverage. Retain the full archive latitude span.
const MAX_COMPACT_SPAN = 40;
const CONTINENTAL_SPAN = 120;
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

// Project each connected line or ring onto longitude. Overlapping runs
// count once, so clusters of separate features cannot inflate the result.
function spansContinentalWindow(intervals: [number, number][]): boolean {
  intervals.sort((a, b) => a[0] - b[0]);
  let start = Infinity,
    end = -Infinity;
  for (const [west, east] of intervals) {
    if (west > end) start = west;
    end = Math.max(end, east);
    if (end - start >= CONTINENTAL_SPAN) return true;
  }
  return false;
}

// In equal-area coordinates (longitude, sine of latitude), polygon area is
// proportional to surface coverage. Signed ring moments subtract interior holes.
function polygonFootprint(tile: VectorTile, polygonsOnly = false) {
  let area = 0,
    areaSquared = 0,
    latitudeMoment = 0;
  for (const layer of Object.values(tile.layers)) {
    for (let i = 0; i < layer.length; i++) {
      const feature = layer.feature(i);
      if (feature.type !== 3) {
        if (polygonsOnly) return;
        continue;
      }
      let featureArea = 0,
        featureMoment = 0;
      for (const ring of feature.loadGeometry()) {
        let previousX = 0,
          previousY = 0;
        for (let j = 0; j < ring.length; j++) {
          // A ring is continuous in tile space, including the date-line buffer.
          const x = (ring[j].x - ring[0].x) / layer.extent;
          const y = Math.tanh(Math.PI * (1 - (2 * ring[j].y) / layer.extent));
          if (j > 0) {
            const cross = x * previousY - previousX * y;
            featureArea += cross;
            featureMoment += ((previousY + y) * cross) / 3;
          }
          previousX = x;
          previousY = y;
        }
      }
      if (featureArea > 0) {
        area += featureArea;
        areaSquared += featureArea * featureArea;
        latitudeMoment += featureMoment;
      }
    }
  }
  if (!area) return;
  const footprintLat =
    (Math.asin(Math.max(-1, Math.min(1, latitudeMoment / area))) * 180) /
    Math.PI;
  return {
    latitude: footprintLat,
    effectiveCount: (area * area) / areaSquared,
  };
}

function footprintCenterY(latitude: number, top: number, bottom: number) {
  const y = MercatorCoordinate.fromLngLat([0, latitude]).y;
  return (
    0.75 * Math.max(top, Math.min(y, bottom)) + (0.25 * (top + bottom)) / 2
  );
}

function polygonFrame(tile: VectorTile, bounds: Bounds): Bounds {
  const footprint = polygonFootprint(tile);
  if (!footprint) return bounds;
  const [west, south, east, north] = bounds;
  const top = MercatorCoordinate.fromLngLat([0, north]).y;
  const bottom = MercatorCoordinate.fromLngLat([0, south]).y;
  const centerY = footprintCenterY(footprint.latitude, top, bottom);
  const scale = footprint.effectiveCount >= 100 ? 0.75 : 1;
  const height = (bottom - top) * scale;
  const northY = Math.max(0, Math.min(1 - height, centerY - height / 2));
  const inset = ((east - west) * (1 - scale)) / 2;
  return [
    west + inset,
    new MercatorCoordinate(0, northY + height).toLngLat().lat,
    east - inset,
    new MercatorCoordinate(0, northY).toLngLat().lat,
  ];
}

function sampledFootprint(
  tile: VectorTile,
  header: Header
): Bounds | undefined {
  const connected: [number, number][] = [];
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
        let partWest = Infinity,
          partEast = -Infinity;
        let previous: number | undefined;
        for (const point of part) {
          const raw = (point.x / layer.extent) * 360 - 180;
          // A line across the world must not collapse to two nearby endpoints.
          if (previous !== undefined && Math.abs(raw - previous) > 180) return;
          previous = raw;
          const lon = raw + 360 * Math.round((header.centerLon - raw) / 360);
          partWest = Math.min(partWest, lon);
          partEast = Math.max(partEast, lon);
          minY = Math.min(minY, point.y / layer.extent);
          maxY = Math.max(maxY, point.y / layer.extent);
        }
        west = Math.min(west, partWest);
        east = Math.max(east, partEast);
        if (east - west > 180) return;
        if (feature.type !== 1 && partWest < partEast)
          connected.push([partWest, partEast]);
      }
    }
  }
  const centerY = MercatorCoordinate.fromLngLat([
    header.centerLon,
    header.centerLat,
  ]).y;
  if (
    header.centerLon < west ||
    header.centerLon > east ||
    centerY < minY ||
    centerY > maxY
  )
    return;
  const compact =
    east - west <= MAX_COMPACT_SPAN &&
    header.maxLat - header.minLat <= MAX_COMPACT_SPAN;
  // Broad layers already occupy much of a hemisphere. A small margin
  // preserves detail and avoids fitting unnecessarily close to the poles.
  if (!compact) {
    if (!spansContinentalWindow(connected)) return;
    return polygonFrame(tile, [
      west - 3,
      Math.max(-MAX_MERCATOR_LAT, header.minLat - 2),
      east + 3,
      Math.min(MAX_MERCATOR_LAT, header.maxLat + 2),
    ]);
  }
  if (count < 3) return;
  const lonPad = Math.max(0.5, (east - west) * 0.1);
  const latPad = Math.max(0.5, (header.maxLat - header.minLat) * 0.1);
  return [
    west - lonPad,
    Math.max(-MAX_MERCATOR_LAT, header.minLat - latPad),
    east + lonPad,
    Math.min(MAX_MERCATOR_LAT, header.maxLat + latPad),
  ];
}

async function sampleWorldTile<T>(
  archive: PMTiles,
  header: Header,
  deadline: number,
  sample: (tile: VectorTile) => T
) {
  const budget = Math.min(1000, deadline - performance.now() - 50);
  if (budget > 0 && header.tileType === TileType.Mvt && header.minZoom === 0) {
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
      if (tile && tile.data.byteLength <= 1024 * 1024)
        return sample(new VectorTile(new PbfReader(new Uint8Array(tile.data))));
    } catch {
      // The suggested camera is usable even if the optional tile is not.
    } finally {
      clearTimeout(timer);
    }
  }
}

export async function pmtilesOpeningBounds(
  resource: Resource,
  deadline: number,
  catalogRegion?: Bounds,
  onRegionalCenter?: (latitude: number) => void
): Promise<Bounds | undefined> {
  const request = resource.requestTransform?.(resource.url, 'tile');
  // FetchSource cannot express an explicit omit policy. Keep the normal
  // viewer camera when an optional archive read cannot honor that policy.
  if (request?.credentials === 'omit') return catalogRegion;
  const archive = new PMTiles(
    new PreviewSource(
      request?.url ?? resource.url,
      new Headers(request?.headers),
      request?.credentials
    )
  );
  const header = await archive.getHeader();
  const coverage = validBounds([
    header.minLon,
    header.minLat,
    header.maxLon,
    header.maxLat,
  ]);
  if (!coverage) return catalogRegion;
  if (coverage[2] - coverage[0] < NEAR_GLOBAL_LONGITUDE_SPAN) {
    const bounds = catalogRegion ?? coverage;
    const [, south, , north] = bounds;
    if (
      onRegionalCenter &&
      south > -MAX_MERCATOR_LAT &&
      north < MAX_MERCATOR_LAT
    ) {
      const footprint = await sampleWorldTile(
        archive,
        header,
        deadline,
        (tile) => polygonFootprint(tile, true)
      );
      if (
        footprint &&
        footprint.latitude >= south &&
        footprint.latitude <= north
      ) {
        const y = footprintCenterY(
          footprint.latitude,
          MercatorCoordinate.fromLngLat([0, north]).y,
          MercatorCoordinate.fromLngLat([0, south]).y
        );
        onRegionalCenter(new MercatorCoordinate(0, y).toLngLat().lat);
      }
    }
    return bounds;
  }
  if (catalogRegion) return catalogRegion;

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

  const frame = await sampleWorldTile(archive, header, deadline, (tile) =>
    sampledFootprint(tile, header)
  );
  if (frame) return frame;

  // Fit a continental window to the available pixels. Symmetric Mercator
  // offsets keep the suggested latitude centered when MapLibre fits bounds.
  const y = MercatorCoordinate.fromLngLat([centerLon, centerLat]).y;
  const halfHeight = 1 / 10;
  const northY = Math.max(0, Math.min(1 - 2 * halfHeight, y - halfHeight));
  return [
    centerLon - CONTINENTAL_SPAN / 2,
    new MercatorCoordinate(0, northY + 2 * halfHeight).toLngLat().lat,
    centerLon + CONTINENTAL_SPAN / 2,
    new MercatorCoordinate(0, northY).toLngLat().lat,
  ];
}
