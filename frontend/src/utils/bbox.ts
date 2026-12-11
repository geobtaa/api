import type { Bounds } from './geometryUtils';

export function clearGeoFilter(params: URLSearchParams) {
  params.delete('geo_label');
  for (const key of Array.from(params.keys())) {
    if (key.startsWith('include_filters[geo]')) params.delete(key);
  }
}

/** Map coordinates for the active filter, including boxes across the date line. */
export function getSearchBounds(params: URLSearchParams): Bounds | null {
  if (params.get('include_filters[geo][type]') !== 'bbox') return null;
  const coordinate = (corner: string, axis: string) => {
    const value = params.get(`include_filters[geo][${corner}][${axis}]`);
    return value?.trim() ? Number(value) : NaN;
  };
  const north = coordinate('top_left', 'lat');
  const west = coordinate('top_left', 'lon');
  const south = coordinate('bottom_right', 'lat');
  const east = coordinate('bottom_right', 'lon');
  if (
    ![north, west, south, east].every(Number.isFinite) ||
    north > 90 ||
    south < -90 ||
    north <= south ||
    Math.abs(west) > 180 ||
    Math.abs(east) > 180 ||
    west === east
  )
    return null;
  return [
    [south, west],
    [north, east < west ? east + 360 : east],
  ];
}

/**
 * Parse dcat_bbox string (ENVELOPE or CSV) to Leaflet bounds [[south, west], [north, east]].
 * Returns null if the string cannot be parsed.
 */
const WEB_MERCATOR_TILE_SIZE = 256;
const WEB_MERCATOR_MAX_LAT = 85.05112878;

export interface BBoxSearchEnvelope {
  topLeft: {
    lat: number;
    lon: number;
  };
  bottomRight: {
    lat: number;
    lon: number;
  };
}

function clampSearchLatitude(latitude: number): number {
  return Math.max(-90, Math.min(90, latitude));
}

export function normalizeSearchLongitude(longitude: number): number {
  const normalized = ((((longitude + 180) % 360) + 360) % 360) - 180;
  return normalized === -180 && longitude > 0 ? 180 : normalized;
}

export function normalizeBboxSearchEnvelope(
  west: number,
  south: number,
  east: number,
  north: number
): BBoxSearchEnvelope | null {
  if (![west, south, east, north].every(Number.isFinite)) return null;

  const northLat = clampSearchLatitude(Math.max(south, north));
  const southLat = clampSearchLatitude(Math.min(south, north));
  if (northLat <= southLat) return null;

  const rawLongitudeSpan = east - west;
  let westLon: number;
  let eastLon: number;

  if (Math.abs(rawLongitudeSpan) >= 360) {
    westLon = -180;
    eastLon = 180;
  } else {
    westLon = normalizeSearchLongitude(west);
    eastLon = normalizeSearchLongitude(east);
  }

  if (westLon === eastLon) {
    if (rawLongitudeSpan === 0) return null;
    westLon = -180;
    eastLon = 180;
  }

  return {
    topLeft: {
      lat: northLat,
      lon: westLon,
    },
    bottomRight: {
      lat: southLat,
      lon: eastLon,
    },
  };
}

export function parseBboxToLeafletBounds(
  bboxStr: string | undefined
): [[number, number], [number, number]] | null {
  if (!bboxStr || typeof bboxStr !== 'string') return null;

  let coords: [number, number, number, number] | null = null; // [minX, minY, maxX, maxY] (lon, lat)

  const envelopeMatch = bboxStr.match(
    /ENVELOPE\s*\(\s*(-?\d+\.?\d*)\s*,\s*(-?\d+\.?\d*)\s*,\s*(-?\d+\.?\d*)\s*,\s*(-?\d+\.?\d*)\s*\)/i
  );
  if (envelopeMatch) {
    const minX = parseFloat(envelopeMatch[1]);
    const maxX = parseFloat(envelopeMatch[2]);
    const maxY = parseFloat(envelopeMatch[3]);
    const minY = parseFloat(envelopeMatch[4]);
    coords = [minX, minY, maxX, maxY];
  } else {
    const parts = bboxStr.split(',').map((s) => parseFloat(s.trim()));
    if (parts.length === 4 && parts.every((n) => !isNaN(n))) {
      coords = [parts[0], parts[1], parts[2], parts[3]];
    }
  }

  if (!coords) return null;

  // Leaflet: [[south, west], [north, east]]
  return [
    [coords[1], coords[0]],
    [coords[3], coords[2]],
  ];
}

function clampLatitude(latitude: number): number {
  return Math.max(
    -WEB_MERCATOR_MAX_LAT,
    Math.min(WEB_MERCATOR_MAX_LAT, latitude)
  );
}

function longitudeToWorldX(longitude: number, scale: number): number {
  return ((longitude + 180) / 360) * scale;
}

function latitudeToWorldY(latitude: number, scale: number): number {
  const clampedLatitude = clampLatitude(latitude);
  const sinLatitude = Math.sin((clampedLatitude * Math.PI) / 180);
  return (
    (0.5 - Math.log((1 + sinLatitude) / (1 - sinLatitude)) / (4 * Math.PI)) *
    scale
  );
}

function worldXToLongitude(worldX: number, scale: number): number {
  return (worldX / scale) * 360 - 180;
}

function worldYToLatitude(worldY: number, scale: number): number {
  const mercatorN = Math.PI - (2 * Math.PI * worldY) / scale;
  return (180 / Math.PI) * Math.atan(Math.sinh(mercatorN));
}

export function getStaticMapSearchEnvelope(
  latitude: number,
  longitude: number,
  zoom: number,
  width = 640,
  height = 320
): BBoxSearchEnvelope {
  const scale = WEB_MERCATOR_TILE_SIZE * 2 ** zoom;
  const centerX = longitudeToWorldX(longitude, scale);
  const centerY = latitudeToWorldY(latitude, scale);
  const topLeftX = centerX - width / 2;
  const topLeftY = centerY - height / 2;
  const bottomRightX = centerX + width / 2;
  const bottomRightY = centerY + height / 2;

  return {
    topLeft: {
      lat: worldYToLatitude(topLeftY, scale),
      lon: worldXToLongitude(topLeftX, scale),
    },
    bottomRight: {
      lat: worldYToLatitude(bottomRightY, scale),
      lon: worldXToLongitude(bottomRightX, scale),
    },
  };
}
