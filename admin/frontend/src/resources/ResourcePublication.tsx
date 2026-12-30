import { useId, useRef, useState } from 'react';
import { ActionButton, SelectControl } from '../ui/controls';
import { PublicationDialog } from './PublicationDialog';
import type { ResourceDetailData } from './ResourceEditor';
import type { PublicationAction } from './publication';

const states = ['draft', 'published', 'unpublished'] as const;

function stateLabel(state: string) {
  return state.charAt(0).toUpperCase() + state.slice(1);
}

const projectionMessages = {
  pending: 'Updating the Geoportal…',
  live: 'Live on the Geoportal',
  unlisted: 'Visible by direct link or import ID',
};

export function ResourcePublication({
  item,
  dirty,
  disabled,
  saving,
  change,
}: {
  item: ResourceDetailData;
  dirty: boolean;
  disabled: boolean;
  saving: boolean;
  change: (target: PublicationAction) => void;
}) {
  const labelId = useId();
  const statusId = useId();
  const [review, setReview] = useState(false);
  const restore = useRef<HTMLButtonElement>(null);
  const state = item.publication_state;
  const targets = item.publication_targets ?? [];
  const dot =
    state === 'published'
      ? 'bg-success'
      : state === 'unpublished'
        ? 'bg-danger'
        : 'bg-text-muted';
  const projectionMessage =
    item.metadata.gbl_suppressed_b === true &&
    item.projection_status !== 'pending'
      ? state === 'published'
        ? 'Published · Hidden from Geoportal search. Accessible by direct link.'
        : 'Hidden from Geoportal search.'
      : item.projection_status && projectionMessages[item.projection_status];
  const status =
    (!item.can_restore && item.publication_blocker) ||
    (dirty
      ? 'Save your changes first.'
      : saving
        ? 'Saving publication state…'
        : projectionMessage);
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-border px-4 py-2.5 text-sm">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-medium">
        <span id={labelId}>Publication state</span>
        <span className="relative inline-flex items-center">
          <span
            aria-hidden="true"
            className={`pointer-events-none absolute left-3 size-2 rounded-full ${dot}`}
          />
          {targets.length ? (
            <SelectControl
              className="w-40! cursor-pointer py-2! pl-8! font-medium!"
              aria-labelledby={labelId}
              aria-describedby={statusId}
              value={state}
              disabled={disabled || dirty}
              onChange={(event) => {
                const target = targets.find(
                  (value) => value === event.currentTarget.value
                );
                if (target) change(target);
              }}
            >
              {states
                .filter((value) => value === state || targets.includes(value))
                .map((value) => (
                  <option value={value} key={value}>
                    {stateLabel(value)}
                  </option>
                ))}
            </SelectControl>
          ) : (
            <span className="py-2 pl-8">{stateLabel(state)}</span>
          )}
        </span>
        {item.can_restore && (
          <ActionButton
            ref={restore}
            disabled={disabled || dirty}
            onClick={() => setReview(true)}
          >
            Restore to Draft
          </ActionButton>
        )}
        {review && item.can_restore && (
          <PublicationDialog
            scope={`${item.metadata.dct_title_s ?? 'Resource'} (${item.id})`}
            target="restore"
            cancel={() => {
              setReview(false);
              restore.current?.focus();
            }}
            confirm={() => {
              setReview(false);
              change('restore');
            }}
          />
        )}
      </div>
      <span
        id={statusId}
        className="text-xs text-text-secondary sm:ml-auto"
        aria-live="polite"
      >
        {status}
      </span>
    </div>
  );
}

export function PublicationBadge({
  state,
  blocker,
}: {
  state: string;
  blocker?: string | null;
}) {
  if (!state) return null;
  const color =
    state === 'published'
      ? 'bg-success-soft text-success'
      : state === 'unpublished'
        ? 'bg-danger-soft text-danger'
        : 'bg-text-secondary/10 text-text-secondary';
  return (
    <span
      title={blocker ?? undefined}
      className={`ml-auto shrink-0 rounded px-2 py-0.5 text-xs font-medium ${color}`}
    >
      {stateLabel(state)}
    </span>
  );
}
