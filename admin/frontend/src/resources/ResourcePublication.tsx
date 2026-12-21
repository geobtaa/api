import { useState } from 'react';
import { ApiError } from '../api';
import type { Resource } from './ResourcePages';
import { ActionButton } from '../ui/controls';
import { ui } from '../ui/styles';
import type { ResourceDetailData } from './ResourceEditor';

import {
  publicationActions,
  usePublicationChange,
  type PublicationState,
} from './publication';

const projectionMessages = {
  pending: 'Updating the Geoportal…',
  live: 'Live on the Geoportal',
  removed: 'Removed from the Geoportal',
};

export function ResourcePublication({
  item,
  dirty,
  disabled,
  change,
}: {
  item: ResourceDetailData;
  dirty: boolean;
  disabled: boolean;
  change: (target: PublicationState) => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-3 border-b border-border px-4 py-3 text-sm">
      <span className="font-semibold">Publication</span>
      <span
        className={
          item.publication_state === 'published' ? ui.activeBadge : ui.badge
        }
      >
        {item.publication_state}
      </span>
      <span className="text-text-secondary" aria-live="polite">
        {item.publication_blocker ||
          (dirty
            ? 'Save your changes first.'
            : item.projection_status &&
              projectionMessages[item.projection_status])}
      </span>
      <div className="ml-auto flex flex-wrap gap-2">
        {item.publication_targets?.map((target) => (
          <ActionButton
            type="button"
            key={target}
            className={target === 'published' ? ui.primary : ui.secondary}
            disabled={disabled || dirty}
            onClick={() => change(target)}
          >
            {publicationActions[target]}
          </ActionButton>
        ))}
      </div>
    </div>
  );
}

export function ResultPublication({
  item,
  onSaved,
  reload,
}: {
  item: Resource;
  onSaved: (saved: Resource) => void;
  reload: () => void;
}) {
  const savePublication = usePublicationChange();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const targets = item.publication_targets;
  const stale = error?.code === 'stale_version';
  const color =
    item.publication_state === 'published'
      ? 'bg-success-soft text-success'
      : 'bg-surface-muted text-text-secondary';
  if (!targets?.length)
    return (
      <span
        title={item.publication_blocker ?? undefined}
        className={`shrink-0 rounded px-2 py-0.5 text-xs font-semibold ${color}`}
      >
        {item.publication_state}
      </span>
    );
  async function change(target: PublicationState) {
    if (busy || !targets?.includes(target)) return;
    setError(null);
    setBusy(true);
    try {
      onSaved(await savePublication(item, target));
    } catch (e) {
      setError(
        e instanceof ApiError
          ? e
          : new ApiError('Could not change publication.')
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <select
        aria-label={`Publication state for ${item.metadata.dct_title_s} (${item.id})`}
        className={`form-select ml-auto shrink-0 cursor-pointer rounded-md border-border py-1 pr-8 pl-2 text-xs font-semibold hover:border-active focus:ring-active disabled:cursor-wait disabled:opacity-60 ${color}`}
        disabled={busy || stale}
        value={item.publication_state}
        onChange={(event) =>
          void change(event.target.value as PublicationState)
        }
      >
        {[...targets, item.publication_state].sort().map((state) => (
          <option key={state} value={state}>
            {busy && state === item.publication_state
              ? 'Saving…'
              : state[0].toUpperCase() + state.slice(1)}
          </option>
        ))}
      </select>
      {error && (
        <div
          role="alert"
          className="basis-full text-sm text-danger [overflow-wrap:anywhere]"
        >
          {error.message}
          {stale && (
            <ActionButton
              className={ui.textAction}
              onClick={() => {
                setError(null);
                reload();
              }}
            >
              Refresh results
            </ActionButton>
          )}
        </div>
      )}
    </>
  );
}
