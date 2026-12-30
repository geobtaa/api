import type { GeoBlacklightSchemaAardvark } from 'ogm-viewer/lib';

const PMTILES = 'https://github.com/protomaps/PMTiles';
const DOWNLOAD = 'http://schema.org/downloadUrl';

function link(value: unknown) {
  const url =
    typeof value === 'string'
      ? value
      : value && typeof value === 'object' && 'url' in value
        ? value.url
        : null;
  if (typeof url !== 'string' || !url.trim()) return [];
  const label =
    value && typeof value === 'object' && 'label' in value ? value.label : null;
  return [{ url: url.trim(), ...(typeof label === 'string' && { label }) }];
}

// The public API can emit a scalar, a labeled object, or a list. Use the
// same viewer-only copy for the page's visibility check and for OgmRecord.
function viewerReferences(raw: unknown): Record<string, unknown> {
  if (typeof raw === 'string') {
    try {
      raw = JSON.parse(raw);
    } catch {
      return {};
    }
  }
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {};
  const result: Record<string, unknown> = Object.create(null);
  for (const [key, value] of Object.entries(raw)) {
    const uri = key.replace(/\/+$/, '');
    const links = (Array.isArray(value) ? value : [value]).flatMap(link);
    if (!links.length) continue;
    // The portal viewer supports multiple named PMTiles archives and downloads.
    // All other protocols (including supporting metadata) require one URL.
    result[uri] =
      (uri === DOWNLOAD || uri === PMTILES) && typeof value !== 'string'
        ? links
        : links[0].url;
  }
  return result;
}

export function toAardvarkRecord(data: {
  id?: string;
  attributes: { ogm?: object };
}) {
  const ogm = (data.attributes.ogm ?? {}) as Record<string, unknown>;
  const references = viewerReferences(ogm.dct_references_s);

  return {
    ...ogm,
    id: ogm.id ?? data.id ?? '',
    dct_title_s: ogm.dct_title_s ?? '',
    gbl_resourceClass_sm: ogm.gbl_resourceClass_sm ?? [],
    dct_accessRights_s:
      ogm.dct_accessRights_s === 'Restricted' ? 'Restricted' : 'Public',
    gbl_mdVersion_s: ogm.gbl_mdVersion_s ?? ogm.gbl_mdversion_s ?? 'Aardvark',
    dct_references_s: JSON.stringify(references),
  } as unknown as GeoBlacklightSchemaAardvark;
}

/** Content references supported by the pinned OGM Viewer; geometry alone is not a preview. */
export function hasOgmContentPreview(data: {
  attributes: { ogm?: object };
}): boolean {
  const ogm = (data.attributes.ogm ?? {}) as Record<string, unknown>;
  const references = viewerReferences(ogm.dct_references_s);
  const contentReferences = new Set([
    'http://iiif.io/api/image',
    'http://iiif.io/api/presentation#manifest',
    'https://openindexmaps.org',
    PMTILES,
    'https://github.com/mapbox/tilejson-spec',
    'http://geojson.org/geojson-spec.html',
    'https://github.com/cogeotiff/cog-spec',
    'https://wiki.osgeo.org/wiki/Tile_Map_Service_Specification',
    'https://wiki.openstreetmap.org/wiki/Slippy_map_tilenames',
    'urn:x-esri:serviceType:ArcGIS#FeatureLayer',
    'urn:x-esri:serviceType:ArcGIS#DynamicMapLayer',
    'urn:x-esri:serviceType:ArcGIS#ImageMapLayer',
    'urn:x-esri:serviceType:ArcGIS#TiledMapLayer',
  ]);
  return Object.keys(references).some((uri) => {
    if (contentReferences.has(uri)) return true;
    return (
      Boolean(ogm.gbl_wxsIdentifier_s) &&
      [
        'http://www.opengis.net/def/serviceType/ogc/wms',
        'http://www.opengis.net/def/serviceType/ogc/wmts',
      ].includes(uri)
    );
  });
}
