import { useEffect, useRef, useState } from 'react';
import { ApiError, request } from '../api';
import { ActionButton } from '../ui/controls';
import { ui } from '../ui/styles';
import type { Resource } from './ResourcePages';
import type { SavedSelection } from './ResourceSelections';
import {
  useGroupPublicationChange,
  usePublicationChange,
  type PublicationState,
  type PublicationSummary,
} from './publication';

const actions = [
  ['published', 'Publish'],
  ['unpublished', 'Unpublish'],
  ['draft', 'Set as Draft'],
] as const;

export function BulkPublicationMenu({
  single,
  count,
  allMatches,
  getSelection,
  onPublished,
}: {
  single?: Resource;
  count: number;
  allMatches: boolean;
  getSelection: () => Promise<SavedSelection>;
  onPublished: (text: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [group, setGroup] = useState<{
    url: string;
    summary: PublicationSummary;
  } | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const saveOne = usePublicationChange();
  const saveGroup = useGroupPublicationChange();

  useEffect(() => {
    if (!open) return;
    function outside(event: PointerEvent) {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    }
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [open]);

  async function toggle() {
    setOpen(!open);
    if (open || single || group || busy) return;
    setBusy(true);
    setError(null);
    try {
      const selection = await getSelection();
      const url =
        '/api/v1/admin/resources/selections/' +
        selection.selection_id +
        '/publication';
      const summary = await request<PublicationSummary>(url);
      setGroup({ url, summary });
    } catch (e) {
      setOpen(false);
      setError(e as ApiError);
    } finally {
      setBusy(false);
    }
  }

  async function change(target: PublicationState) {
    if (busy) return;
    setOpen(false);
    setBusy(true);
    setError(null);
    try {
      if (single) {
        const result = await saveOne(single, target);
        const action = target === 'draft' ? 'moved to draft' : target;
        onPublished(`${result.metadata.dct_title_s ?? single.id} ${action}.`);
      } else if (group) {
        onPublished(await saveGroup(group.url, group.summary.revision, target));
      }
    } catch (e) {
      setError(e as ApiError);
    } finally {
      setBusy(false);
    }
  }
  const stale =
    error &&
    ['stale_version', 'stale_selection', 'stale_preview'].includes(error.code);
  const eligible = group
    ? Object.values(group.summary.counts).reduce((sum, n) => sum + n, 0)
    : 0;
  return (
    <>
      <div
        className="relative"
        ref={root}
        onBlur={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget)) setOpen(false);
        }}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            setOpen(false);
            trigger.current?.focus();
          }
        }}
      >
        <button
          ref={trigger}
          type="button"
          className={ui.primary + ' gap-2'}
          disabled={!!stale || (busy && !open)}
          aria-expanded={open}
          onClick={toggle}
        >
          {busy && !open ? 'Saving…' : 'Bulk Actions'}
          <span aria-hidden="true">▾</span>
        </button>
        {open && (
          <div
            className="absolute left-0 z-20 mt-1 w-48 rounded-lg border border-border bg-surface py-1 shadow-lg"
            role="group"
            aria-label="Publication State"
          >
            <div className="px-3 pt-2 pb-1 text-xs font-semibold text-text-secondary">
              Publication State
            </div>
            {busy ? (
              <p role="status" className="px-3 py-2">
                Loading counts…
              </p>
            ) : (
              actions.map(([target, label]) => {
                const enabled = single
                  ? single.publication_targets?.includes(target)
                  : group && eligible > (group.summary.counts[target] ?? 0);
                return (
                  <ActionButton
                    key={target}
                    type="button"
                    className="block w-full text-left text-text-primary hover:bg-active-soft focus-visible:bg-active-soft disabled:opacity-50"
                    disabled={!enabled}
                    onClick={() => void change(target)}
                  >
                    {label}
                  </ActionButton>
                );
              })
            )}
            <div className="mt-1 border-t border-border px-3 py-2 text-xs text-text-secondary">
              {allMatches
                ? 'All ' + count.toLocaleString() + ' matches'
                : count.toLocaleString() + ' selected'}
              {!!group?.summary.excluded &&
                ` · ${group.summary.excluded} ineligible`}
            </div>
          </div>
        )}
      </div>
      {error && (
        <div role="alert" className="text-danger">
          {error.message}
          {stale && (
            <ActionButton
              className={ui.textAction}
              onClick={() => onPublished('')}
            >
              Refresh results
            </ActionButton>
          )}
        </div>
      )}
    </>
  );
}
