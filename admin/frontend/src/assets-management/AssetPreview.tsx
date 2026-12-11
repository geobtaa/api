import { useState } from 'react';
import { appUrl } from '../api';
import { base, type Asset } from './api';

import { externalFileUrl, fileFormat, originalFileUrl } from './files';

function previewSources(asset: Asset) {
  const sources: string[] = [];
  if (asset.has_preview && asset.asset_id) {
    sources.push(appUrl(base + '/' + asset.asset_id + '/file?preview=true'));
  }
  for (const [name, value] of Object.entries(asset.derivatives)) {
    if (/^(thumbnail|thumb|preview|small)$/i.test(name)) {
      const url = externalFileUrl(value);
      if (url) sources.push(url);
    }
  }
  // Bridge thumbnails are commonly small original images with opaque storage URLs.
  const webImage = asset.media_type
    ? /^image\/(jpeg|png|webp|gif|avif)$/i.test(asset.media_type)
    : /\.(jpe?g|png|webp|gif|avif)$/i.test(asset.filename);
  const original = originalFileUrl(asset);
  if (
    webImage &&
    original &&
    asset.byte_count != null &&
    asset.byte_count <= 4 * 1024 * 1024
  ) {
    sources.push(original);
  }
  return [...new Set(sources)];
}

export function AssetPreview({ asset }: { asset: Asset }) {
  const [failed, setFailed] = useState<string[]>([]);
  const direct = previewSources(asset).find((src) => !failed.includes(src));
  const resource =
    asset.resource_thumbnail_url &&
    externalFileUrl(asset.resource_thumbnail_url);
  const url =
    direct || (resource && !failed.includes(resource) ? resource : undefined);
  const format = fileFormat(asset);
  const tone = /^(ZIP|GZ|7Z|TAR)$/.test(format)
    ? 'archive'
    : /^(PMTILES|GPKG|GEOJSON|SHP|KML)$/.test(format)
      ? 'spatial'
      : 'document';
  return (
    <div className={'asset-preview ' + (url ? 'image' : tone)}>
      {url ? (
        <img
          src={url}
          alt={
            direct
              ? 'Preview of ' + asset.filename
              : 'Thumbnail of ' +
                (asset.resource_title || 'the attached Resource')
          }
          loading="lazy"
          decoding="async"
          referrerPolicy="no-referrer"
          onError={() => setFailed((prev) => [...prev, url])}
        />
      ) : (
        <span className="asset-paper" aria-hidden="true">
          <b>{format}</b>
        </span>
      )}
      {url && !direct && (
        <span className="asset-context-tag">Resource preview</span>
      )}
    </div>
  );
}
