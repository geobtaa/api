import { describe, expect, it } from 'vitest';
import { OgmRecord, resourcesFor } from 'ogm-viewer/lib';
import {
  hasOgmContentPreview,
  toAardvarkRecord,
} from '../../utils/ogmViewerRecord';

const record = (references: unknown, extra = {}) => ({
  attributes: { ogm: { dct_references_s: references, ...extra } },
});
describe('hasOgmContentPreview', () => {
  it('does not mistake geometry, catalog links or downloads for a layer', () => {
    for (const references of [
      undefined,
      {},
      'null',
      '{invalid',
      {
        'http://schema.org/url': 'https://example.org/catalog',
        'http://schema.org/downloadUrl': 'https://example.org/file.zip',
      },
    ]) {
      expect(
        hasOgmContentPreview(
          record(references, { locn_geometry: 'ENVELOPE(-90,-89,45,44)' })
        )
      ).toBe(false);
    }
  });
  it('accepts serialized and object references for images and map layers', () => {
    for (const key of [
      'http://iiif.io/api/presentation#manifest',
      'http://iiif.io/api/image',
      'http://geojson.org/geojson-spec.html',
      'https://github.com/protomaps/PMTiles',
      'urn:x-esri:serviceType:ArcGIS#FeatureLayer',
    ]) {
      expect(
        hasOgmContentPreview(record({ [key]: 'https://example.org/resource' }))
      ).toBe(true);
      expect(
        hasOgmContentPreview(
          record(
            JSON.stringify({ [key + '/']: 'https://example.org/resource' })
          )
        )
      ).toBe(true);
      expect(hasOgmContentPreview(record({ [key]: '' }))).toBe(false);
    }
  });
  it('requires a layer identifier for WMS and WMTS', () => {
    for (const key of [
      'http://www.opengis.net/def/serviceType/ogc/wms',
      'http://www.opengis.net/def/serviceType/ogc/wmts',
    ]) {
      expect(
        hasOgmContentPreview(record({ [key]: 'https://example.org/service' }))
      ).toBe(false);
      expect(
        hasOgmContentPreview(
          record(
            { [key]: 'https://example.org/service' },
            { gbl_wxsIdentifier_s: 'layer' }
          )
        )
      ).toBe(true);
    }
  });
});

it.each([
  ['pmtiles', 'https://github.com/protomaps/PMTiles'],
  ['cog', 'https://github.com/cogeotiff/cog-spec'],
  ['geojson', 'http://geojson.org/geojson-spec.html'],
  ['openindexmap', 'https://openindexmaps.org'],
  ['tilejson', 'https://github.com/mapbox/tilejson-spec'],
  ['tms', 'https://wiki.osgeo.org/wiki/Tile_Map_Service_Specification'],
  ['xyz', 'https://wiki.openstreetmap.org/wiki/Slippy_map_tilenames'],
  ['iiif-image', 'http://iiif.io/api/image'],
  ['iiif-manifest', 'http://iiif.io/api/presentation#manifest'],
  ['wms', 'http://www.opengis.net/def/serviceType/ogc/wms'],
  ['wmts', 'http://www.opengis.net/def/serviceType/ogc/wmts'],
  ['esri-dynamic-map-layer', 'urn:x-esri:serviceType:ArcGIS#DynamicMapLayer'],
  ['esri-image-map-layer', 'urn:x-esri:serviceType:ArcGIS#ImageMapLayer'],
  ['esri-tiled-map-layer', 'urn:x-esri:serviceType:ArcGIS#TiledMapLayer'],
  ['esri-feature-layer', 'urn:x-esri:serviceType:ArcGIS#FeatureLayer'],
])('loads labeled %s references through the installed viewer', (kind, uri) => {
  const url = 'https://example.org/assets/1';
  const asset = { url, label: 'First' };
  for (const value of [url, asset, [asset], [null, {}, { url: ' ' }, asset]]) {
    const refs = { [uri]: value };
    for (const input of [refs, JSON.stringify(refs)]) {
      const data = record(input, { id: 'map', gbl_wxsIdentifier_s: 'roads' });
      const saved = JSON.stringify(data);
      expect(hasOgmContentPreview(data)).toBe(true);
      const recordForViewer = new OgmRecord(toAardvarkRecord(data));
      expect(resourcesFor(recordForViewer)).toMatchObject([{ kind, url }]);
      expect(JSON.stringify(data)).toEqual(saved);
    }
  }
});

it('retains multiple named PMTiles archives, downloads and supporting metadata', () => {
  const links = [
    { label: 'Roads', url: 'https://example.org/1' },
    { label: 'Parks', url: 'https://example.org/2' },
  ];
  const download = 'http://schema.org/downloadUrl';
  const fgdc = 'http://www.opengis.net/cat/csw/csdgm';
  const data = record({
    'https://github.com/protomaps/PMTiles': links,
    [download]: links,
    [fgdc]: links[0],
  });
  const copy = toAardvarkRecord(data);
  expect(JSON.parse(copy.dct_references_s!)).toMatchObject({
    [download]: links,
    [fgdc]: links[0].url,
  });
  expect(resourcesFor(new OgmRecord(copy)).map((r) => r.url)).toEqual(
    links.map((l) => l.url)
  );
});

it('ignores empty or malformed links', () => {
  expect(
    hasOgmContentPreview(
      record({
        'https://github.com/protomaps/PMTiles': [
          null,
          {},
          { url: 1 },
          { url: ' ' },
        ],
      })
    )
  ).toBe(false);
});
