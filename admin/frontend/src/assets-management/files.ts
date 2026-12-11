import { appUrl } from '../api';
import { base, type Asset } from './api';

export function externalFileUrl(value: string) {
  try {
    const url = new URL(value);
    if (['https:', 'http:'].includes(url.protocol)) return url.href;
  } catch {
    // Some legacy file locations are incomplete.
  }
  return undefined;
}

export function originalFileUrl(asset: Asset) {
  if (asset.original_url) return externalFileUrl(asset.original_url);
  if (asset.asset_id) return appUrl(base + '/' + asset.asset_id + '/file');
}

export function fileFormat(asset: Asset) {
  const extension = asset.filename
    .match(/\.([a-z0-9]{1,10})$/i)?.[1]
    ?.toUpperCase();
  return extension || asset.media_type?.split('/')[1]?.toUpperCase() || 'File';
}

export function fileSize(bytes: number | null) {
  if (bytes == null) return 'Size unknown';
  const power =
    bytes > 0 ? Math.min(4, Math.max(0, Math.floor(Math.log10(bytes) / 3))) : 0;
  const unit = ['byte', 'kilobyte', 'megabyte', 'gigabyte', 'terabyte'][power];
  return Intl.NumberFormat(undefined, {
    style: 'unit',
    unit,
    maximumFractionDigits: 1,
  }).format(bytes / 1000 ** power);
}
