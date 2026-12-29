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

export function usePublicationChange() {
  const receipt = useRef<{ url: string; body: string; key: string } | null>(
    null
  );
  return (item: Resource, target: PublicationState) => {
    const url = resourceApiPath(item.id) + '/publication';
    const body = JSON.stringify({ lock_version: item.lock_version, target });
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
  exclusion_reasons: Record<string, number>;
  revision: string;
};
type Result = { target: PublicationState; changed: number };

export function useGroupPublicationChange() {
  const receipt = useRef<{ url: string; body: string; key: string } | null>(
    null
  );
  return async (url: string, revision: string, target: PublicationState) => {
    const body = JSON.stringify({ target, revision });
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
      (result.target === 'draft'
        ? ' moved to draft.'
        : ' ' + result.target + '.') +
      ' Geoportal refresh queued.';
    receipt.current = null;
    return message;
  };
}
