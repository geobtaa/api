import { expect, it } from 'vitest';
import { resourcesFor, type GeoBlacklightSchemaAardvark } from 'ogm-viewer/lib';
import { preparePreview } from './viewerRecord';

const metadata: GeoBlacklightSchemaAardvark = {
  id: 'map',
  dct_title_s: 'Sample',
  gbl_resourceClass_sm: ['Other'],
  dct_accessRights_s: 'Public',
  gbl_mdVersion_s: 'Aardvark',
  gbl_wxsIdentifier_s: 'roads',
};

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
])('passes a labeled %s asset to OGM Viewer as a URL', (kind, uri) => {
  const url = 'https://example.org/assets/1';
  const encoded = JSON.stringify({ [uri]: [{ url, label: 'First' }] });
  const saved = { ...metadata, dct_references_s: encoded };
  const preview = preparePreview(saved);
  expect(preview.choices).toEqual([]);
  expect(resourcesFor(preview.record({}))).toMatchObject([{ kind, url }]);
  expect(saved.dct_references_s).toBe(encoded);
});

it('preserves download links, scalar references and supporting metadata alongside a map', () => {
  const download = 'https://example.org/data.zip';
  const fgdc = 'https://example.org/metadata.xml';
  const geojson = 'https://example.org/geo.json';
  const preview = preparePreview({
    ...metadata,
    dct_references_s: JSON.stringify({
      'http://schema.org/downloadUrl': download,
      'http://www.opengis.net/cat/csw/csdgm': [
        { url: fgdc, label: 'Metadata' },
      ],
      'http://geojson.org/geojson-spec.html': geojson,
      'https://github.com/protomaps/PMTiles': [],
    }),
  });
  const record = preview.record({});
  expect(record.references.downloadUrl).toBe(download);
  expect(record.references.metadataLinks).toMatchObject([{ url: fgdc }]);
  expect(resourcesFor(record)).toMatchObject([
    { kind: 'geojson', url: geojson },
  ]);
});
