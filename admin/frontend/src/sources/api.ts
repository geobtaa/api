export { request, ApiError, type Page } from '../api';
export const sourceBase = '/api/v1/admin/sources';
export type Source = {
  source_id: string;
  legacy_code?: string | null;
  code: string | null;
  organization: string | null;
  btaa_contributor: string | null;
  platform: string | null;
  status: string;
  content_type: string[];
  geographic_scope: string[];
  created_at: string;
  title: string;
  description: string;
  landing_page: string | null;
  admin_notes: string;
  lock_version: number;
  updated_at: string;
};
export type SourceContract = {
  can_delete?: boolean;
  can_publish?: boolean;
  create: boolean;
  update: boolean;
  activity_read: boolean;
  resource_read: boolean;
  set_read?: boolean;
  fields: Record<
    string,
    {
      maxLength?: number;
      default?: string | null;
      enum?: string[];
      anyOf?: { enum?: string[] }[];
    }
  >;
};
export function sourceResources(id: string) {
  return new URLSearchParams({ filters: JSON.stringify({ source: [id] }) });
}
