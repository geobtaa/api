import { request } from '../api';
import { resourceApiPath } from '../urlIds';
import type { Resource } from './ResourcePages';

/** Save a Resource's managing Set (null makes it standalone). The ID never changes. */
export async function saveResourceSet(
  item: Pick<Resource, 'id' | 'set_id' | 'lock_version'>,
  target: string | null,
  key: string = crypto.randomUUID(),
  source?: string | null
) {
  return request<{ set_id: string | null; lock_version: number }>(
    `${resourceApiPath(item.id)}/set`,
    {
      method: 'PUT',
      headers: {
        'Content-Type': 'application/json',
        'Idempotency-Key': key,
        'X-GEOMG-Request': '1',
      },
      body: JSON.stringify({
        source_set_id: item.set_id,
        target_source_id: source,
        target_set_id: target,
        resource_version: item.lock_version,
      }),
    }
  );
}

export type GroupAssociationResult = {
  report_url?: string;
  target_set_id: string | null;
  changed: number;
  unchanged: number;
  excluded: number;
  exclusion_reasons: Record<string, number>;
  exclusions: { resource_id: string; reason: string }[];
};

export function plural(count: number) {
  return `${count.toLocaleString()} Resource${count === 1 ? '' : 's'}`;
}

/** Summarize a batch Set change, naming excluded rows so staff can follow up. */
export function describeSetChange(
  result: GroupAssociationResult,
  title: string | null
) {
  const destination = result.target_set_id
    ? `to ${title ?? result.target_set_id}`
    : 'out of their Sets (now standalone)';
  const parts = [`Moved ${plural(result.changed)} ${destination}.`];
  if (result.unchanged)
    parts.push(`${plural(result.unchanged)} already there.`);
  if (result.excluded) {
    const shown = result.exclusions
      .slice(0, 10)
      .map((row) => `${row.resource_id} (${row.reason})`)
      .join('; ');
    const more =
      result.excluded > 10
        ? `; and ${(result.excluded - 10).toLocaleString()} more`
        : '';
    parts.push(`${plural(result.excluded)} excluded: ${shown}${more}.`);
  }
  return parts.join(' ');
}
