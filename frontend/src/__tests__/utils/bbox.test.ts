import { describe, expect, it } from 'vitest';
import {
  clearGeoFilter,
  getSearchBounds,
  getStaticMapSearchEnvelope,
  normalizeBboxSearchEnvelope,
} from '../../utils/bbox';

describe('search area parameters', () => {
  const area = {
    'include_filters[geo][type]': 'bbox',
    'include_filters[geo][top_left][lat]': '10',
    'include_filters[geo][top_left][lon]': '170',
    'include_filters[geo][bottom_right][lat]': '0',
    'include_filters[geo][bottom_right][lon]': '-175',
  };

  it('keeps a date-line crossing box narrow and accepts zero coordinates', () => {
    expect(getSearchBounds(new URLSearchParams(area))).toEqual([
      [0, 170],
      [10, 185],
    ]);
  });

  it('ignores incomplete or invalid boxes', () => {
    const params = new URLSearchParams(area);
    const lat = 'include_filters[geo][top_left][lat]';
    params.delete(lat);
    expect(getSearchBounds(params)).toBeNull();
    for (const value of ['', 'NaN', '-1', '91']) {
      params.set(lat, value);
      expect(getSearchBounds(params)).toBeNull();
    }
  });

  it('clears the place label with its area and keeps the keyword', () => {
    const params = new URLSearchParams({
      ...area,
      geo_label: 'Pacific',
      q: 'water',
    });
    clearGeoFilter(params);
    expect(params.toString()).toBe('q=water');
  });
});

describe('getStaticMapSearchEnvelope', () => {
  it('returns a valid northwest/southeast envelope around the center point', () => {
    const envelope = getStaticMapSearchEnvelope(39.1702, -86.5235, 15);

    expect(envelope.topLeft.lat).toBeGreaterThan(39.1702);
    expect(envelope.topLeft.lon).toBeLessThan(-86.5235);
    expect(envelope.bottomRight.lat).toBeLessThan(39.1702);
    expect(envelope.bottomRight.lon).toBeGreaterThan(-86.5235);
  });

  it('gets tighter as zoom increases', () => {
    const zoom14 = getStaticMapSearchEnvelope(39.1702, -86.5235, 14);
    const zoom16 = getStaticMapSearchEnvelope(39.1702, -86.5235, 16);
    const zoom14Width = zoom14.bottomRight.lon - zoom14.topLeft.lon;
    const zoom16Width = zoom16.bottomRight.lon - zoom16.topLeft.lon;

    expect(zoom16Width).toBeLessThan(zoom14Width);
  });
});

describe('normalizeBboxSearchEnvelope', () => {
  it('wraps Leaflet world-copy longitudes into the valid search range', () => {
    const envelope = normalizeBboxSearchEnvelope(73.85, -2.92, -198.96, 89.07);

    expect(envelope?.topLeft.lat).toBe(89.07);
    expect(envelope?.topLeft.lon).toBeCloseTo(73.85);
    expect(envelope?.bottomRight.lat).toBe(-2.92);
    expect(envelope?.bottomRight.lon).toBeCloseTo(161.04);
  });

  it('uses the full longitude range when the map view spans the whole world', () => {
    const envelope = normalizeBboxSearchEnvelope(-220, -11, 220, 75);

    expect(envelope?.topLeft.lon).toBe(-180);
    expect(envelope?.bottomRight.lon).toBe(180);
  });
});
