import { useRef } from 'react';
import { request } from '../api';
import { resourceApiPath } from '../urlIds';
import type { ResourceDetailData } from './ResourceEditor';
import type { Resource } from './ResourcePages';

export const publicationActions = {
  draft: 'Move to draft',
  unpublished: 'Unpublish',
  published: 'Publish',
};
export type PublicationState = keyof typeof publicationActions;
export type PublicationAction = PublicationState | 'restore';

function publicationRequest(action: PublicationAction) {
  return action === 'restore'
    ? { target: 'draft', restore_retired: true }
    : { target: action };
}

export function publicationVerb(action: PublicationAction) {
  if (action === 'restore') return 'restored to draft';
  return action === 'draft' ? 'moved to draft' : action;
}

export function usePublicationChange() {
  const receipt = useRef<{ url: string; body: string; key: string } | null>(
    null
  );
  return (item: Resource, target: PublicationAction) => {
    const url = resourceApiPath(item.id) + '/publication';
    const body = JSON.stringify({
      lock_version: item.lock_version,
      ...publicationRequest(target),
    });
    if (receipt.current?.url !== url || receipt.current.body !== body) {
      receipt.current = { url, body, key: crypto.randomUUID() };
    }
    return request<ResourceDetailData>(url, {
      method: 'PUT',
      headers: {
        'Content-Type': 'application/json',
        'X-GEOMG-Request': '1',
        'Idempotency-Key': receipt.current.key,
      },
      body,
    });
  };
}

export type PublicationSummary = {
  counts: Partial<Record<PublicationState, number>>;
  excluded: number;
  restorable: number;
  exclusion_reasons: Record<string, number>;
  revision: string;
};
type Result = { target: PublicationState; changed: number };

export function excludedLabel(summary: PublicationSummary) {
  return summary.restorable === summary.excluded && summary.excluded > 0
    ? 'retired'
    : 'ineligible';
}

export function affectedCount(
  summary: PublicationSummary,
  target: PublicationAction
) {
  if (target === 'restore') return summary.restorable;
  return Object.entries(summary.counts).reduce(
    (total, [state, count]) => (state === target ? total : total + count),
    0
  );
}

export function useGroupPublicationChange() {
  const receipt = useRef<{ url: string; body: string; key: string } | null>(
    null
  );
  return async (url: string, revision: string, target: PublicationAction) => {
    const body = JSON.stringify({ ...publicationRequest(target), revision });
    if (receipt.current?.body !== body || receipt.current.url !== url)
      receipt.current = { url, body, key: crypto.randomUUID() };
    const result = await request<Result>(url, {
      method: 'PUT',
      headers: {
        'Content-Type': 'application/json',
        'X-GEOMG-Request': '1',
        'Idempotency-Key': receipt.current.key,
      },
      body,
    });
    const message =
      result.changed.toLocaleString() +
      (result.changed === 1 ? ' Resource' : ' Resources') +
      ` ${publicationVerb(target)}. Geoportal refresh queued.`;
    receipt.current = null;
    return message;
  };
}
