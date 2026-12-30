import { request } from '../api';

export const base = '/api/v1/admin/assets';
export type Asset = {
  asset_id: string | null;
  bridge_row_id?: number | null;
  legacy_id: string | null;
  friendly_id: string | null;
  resource_id: string | null;
  resource_title: string | null;
  resource_thumbnail_url: string | null;
  set_id: string | null;
  filename: string;
  title: string;
  label: string | null;
  reference_type: string | null;
  thumbnail: boolean;
  position: number;
  revision: number;
  byte_count: number | null;
  media_type: string | null;
  derivatives: Record<string, string>;
  checksums: Record<string, string>;
  integrity: string;
  has_preview: boolean;
  original_url: string | null;
};
export type Options = {
  max_upload_bytes: number;
  writes_enabled: boolean;
  can_attach: boolean;
  personal_inbox: boolean;
  deleted_inbox_set_ids: string[];
  sets: { set_id: string; title: string }[];
  types: string[];
  manifest: boolean;
  download_results: boolean;
};
export const mutate = <T>(
  path: string,
  body: unknown,
  method = 'POST',
  key?: string,
  signal?: AbortSignal
) =>
  request<T>(base + path, {
    method,
    signal,
    headers: {
      'X-GEOMG-Request': '1',
      'Content-Type': 'application/json',
      ...(key ? { 'Idempotency-Key': key } : {}),
    },
    body: JSON.stringify(body),
  });
export function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : 'The request failed.';
}
