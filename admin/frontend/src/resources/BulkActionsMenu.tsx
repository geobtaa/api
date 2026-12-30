import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router';
import { ApiError, request } from '../api';
import { DeleteDialog } from '../ui/CatalogDeletion';
import { BulkSetDialog } from './BulkSetDialog';
import { PublicationDialog } from './PublicationDialog';
import { ActionButton } from '../ui/controls';
import { ui } from '../ui/styles';
import type { Resource } from './ResourcePages';
import type { SavedSelection } from './ResourceSelections';
import {
  affectedCount,
  excludedLabel,
  publicationVerb,
  useGroupPublicationChange,
  usePublicationChange,
  type PublicationAction,
  type PublicationSummary,
} from './publication';

const actions = [
  ['published', 'Publish'],
  ['unpublished', 'Unpublish'],
  ['draft', 'Set as Draft'],
] as const;
const item =
  'block w-full rounded-md px-3 py-2 text-left text-text-primary no-underline hover:bg-active-soft focus-visible:bg-active-soft disabled:opacity-50';

export function BulkActionsMenu({
  single,
  allMatches,
  canPublishGroup,
  canAssociate,
  bulk,
  canSelect,
  selected,
  exportUrl,
  onDelete,
  getSelection,
  onPublished,
}: {
  single?: Resource;
  allMatches: SavedSelection | null;
  canPublishGroup?: boolean;
  canAssociate?: boolean;
  bulk: boolean;
  canSelect: boolean;
  selected: string[];
  exportUrl: string;
  onDelete?: () => void;
  getSelection: () => Promise<SavedSelection>;
  onPublished: (text: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [moving, setMoving] = useState(false);
  const [review, setReview] = useState<PublicationAction | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [group, setGroup] = useState<PublicationSummary | null>(null);
  const [loadError, setLoadError] = useState('');
  const selection = useRef<Promise<SavedSelection> | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const saveOne = usePublicationChange();
  const saveGroup = useGroupPublicationChange();
  const navigate = useNavigate();
  const publish = single
    ? single.can_restore || !!single.publication_targets?.length
    : canPublishGroup;
  useEffect(() => {
    if (!open) return;
    function outside(event: PointerEvent) {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    }
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [open]);

  // The parent keys this menu by scope. Share the exact same snapshot for
  // publication, editing and review, even if the preview is still loading.
  function snapshot() {
    selection.current ??= getSelection().catch((e) => {
      selection.current = null;
      throw e;
    });
    return selection.current;
  }
  async function publicationUrl() {
    const saved = await snapshot();
    return (
      '/api/v1/admin/resources/selections/' +
      saved.selection_id +
      '/publication'
    );
  }
  async function toggle() {
    setOpen(!open);
    if (open || single || !publish || group) return;
    setLoadError('');
    try {
      setGroup(await request<PublicationSummary>(await publicationUrl()));
    } catch (e) {
      setLoadError((e as Error).message);
    }
  }

  async function run(action: PublicationAction | 'edit' | 'review') {
    if (saving) return;
    setOpen(false);
    setSaving(true);
    setError(null);
    try {
      if (action === 'edit' || action === 'review') {
        const saved = await snapshot();
        navigate(
          '/resources/selections/' +
            saved.selection_id +
            (action === 'edit' ? '/bulk-edit' : '')
        );
      } else if (single) {
        const result = await saveOne(single, action);
        const verb = publicationVerb(action);
        onPublished(`${result.metadata.dct_title_s ?? single.id} ${verb}.`);
      } else if (group) {
        onPublished(
          await saveGroup(await publicationUrl(), group.revision, action)
        );
      }
    } catch (e) {
      setError(e as ApiError);
    } finally {
      setSaving(false);
    }
  }
  const stale =
    error &&
    ['stale_version', 'stale_selection', 'stale_preview'].includes(error.code);
  return (
    <>
      <div
        className="sm:relative"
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
          className="inline-flex min-h-9 items-center gap-2 rounded-full bg-primary px-4 font-semibold text-white hover:bg-primary-hover disabled:opacity-50"
          disabled={!!stale || saving}
          aria-expanded={open}
          onClick={toggle}
        >
          {saving ? 'Saving…' : 'Bulk Actions'}
          <svg
            width="14"
            height="14"
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            aria-hidden="true"
          >
            <path d="m3 6 5 5 5-5" />
          </svg>
        </button>
        {open && (
          <div className="absolute top-full left-2 z-20 mt-1 max-h-[55dvh] w-56 overflow-auto rounded-lg border border-border bg-surface p-1.5 shadow-lg sm:left-0">
            {publish && (
              <div
                role="group"
                aria-label="Publication State"
                className="mb-1 border-b border-border pb-1"
              >
                <div className="px-3 py-1.5 text-xs font-semibold text-text-secondary">
                  Publication State
                </div>
                {loadError ? (
                  <p role="alert" className="px-3 text-danger">
                    {loadError}
                  </p>
                ) : !single && !group ? (
                  <p role="status" className="px-3 py-2">
                    Loading counts…
                  </p>
                ) : single?.can_restore ? null : (
                  actions.map(([target, label]) => {
                    const enabled = single
                      ? single.publication_targets?.includes(target)
                      : group && affectedCount(group, target) > 0;
                    return (
                      <ActionButton
                        key={target}
                        type="button"
                        className={item}
                        disabled={!enabled}
                        onClick={() => {
                          if (single) return void run(target);
                          setOpen(false);
                          setReview(target);
                        }}
                      >
                        {label}
                      </ActionButton>
                    );
                  })
                )}
                {(single?.can_restore || (group?.restorable ?? 0) > 0) && (
                  <ActionButton
                    className={item}
                    onClick={() => {
                      setOpen(false);
                      setReview('restore');
                    }}
                  >
                    Restore to Draft
                  </ActionButton>
                )}
                {!!group?.excluded && (
                  <div className="px-3 py-1 text-xs text-text-secondary">
                    <strong>
                      {group.excluded.toLocaleString()} {excludedLabel(group)}
                    </strong>
                    <ul className="my-1 list-disc space-y-1 pl-4">
                      {Object.entries(group.exclusion_reasons ?? {}).map(
                        ([reason, count]) => (
                          <li key={reason}>
                            {count.toLocaleString()} · {reason}
                          </li>
                        )
                      )}
                    </ul>
                    <ActionButton
                      className={ui.textAction}
                      onClick={() => void run('review')}
                    >
                      Review affected Resources
                    </ActionButton>
                  </div>
                )}
              </div>
            )}
            {single?.publication_blocker && !single.can_restore && (
              <p className="px-3 py-1 text-xs text-text-secondary">
                {single.publication_blocker}
              </p>
            )}
            {canAssociate && (
              <ActionButton
                className={item}
                onClick={() => {
                  setOpen(false);
                  setMoving(true);
                }}
              >
                Change Set
              </ActionButton>
            )}
            {bulk && (
              <ActionButton className={item} onClick={() => void run('edit')}>
                Edit metadata
              </ActionButton>
            )}
            <a className={item} href={exportUrl} onClick={() => setOpen(false)}>
              Export selected CSV
            </a>
            {canSelect && !group?.excluded && (
              <ActionButton className={item} onClick={() => void run('review')}>
                {allMatches
                  ? 'Review saved selection'
                  : 'Save and review selection'}
              </ActionButton>
            )}
            {onDelete && (
              <div className="mt-1 border-t border-border pt-1">
                <ActionButton
                  className="block w-full rounded-md px-3 py-2 text-left text-danger hover:bg-danger-soft focus-visible:bg-danger-soft"
                  onClick={() => {
                    setOpen(false);
                    setDeleting(true);
                  }}
                >
                  Delete selected
                </ActionButton>
              </div>
            )}
          </div>
        )}
      </div>
      {review && (group || single?.can_restore) && (
        <PublicationDialog
          scope={
            single
              ? `${single.metadata.dct_title_s ?? 'Resource'} (${single.id})`
              : allMatches
                ? `All ${allMatches.total.toLocaleString()} matches across all pages`
                : `${selected.length.toLocaleString()} Resources selected on this page`
          }
          summary={group ?? undefined}
          target={review}
          cancel={() => {
            setReview(null);
            trigger.current?.focus();
          }}
          confirm={() => {
            setReview(null);
            void run(review);
          }}
        />
      )}
      {moving && (
        <BulkSetDialog
          count={allMatches?.total ?? selected.length}
          getSelection={snapshot}
          cancel={() => {
            setMoving(false);
            trigger.current?.focus();
          }}
          done={(message) => {
            setMoving(false);
            onPublished(message);
          }}
        />
      )}
      {deleting && onDelete && (
        <DeleteDialog
          kind="resources"
          ids={selected}
          savedSelection={allMatches}
          cancel={() => {
            setDeleting(false);
            trigger.current?.focus();
          }}
          done={onDelete}
        />
      )}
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
