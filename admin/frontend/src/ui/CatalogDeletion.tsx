import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router';
import { ApiError, request } from '../api';
import { ActionButton, TextInput } from './controls';
import { ui } from './styles';

type Kind = 'sources' | 'sets' | 'resources';
type Preview = {
  counts: Record<Kind, number>;
  can_cascade: boolean;
  sets_with_open_tasks: string[];
  preview_hash: string;
};
const names = { sources: 'Source', sets: 'Set', resources: 'Resource' };
const relatedKinds: Record<Kind, Kind[]> = {
  sources: ['sets', 'resources'],
  sets: ['resources'],
  resources: [],
};
const endpoint = '/api/v1/admin/catalog-deletions';

function deletionScope(
  kind: Kind,
  ids: string[],
  cascade: boolean,
  selectionId?: string
) {
  return selectionId
    ? { kind, selection_id: selectionId, cascade }
    : { kind, ids, cascade };
}

function count(kind: Kind, n: number) {
  return `${n.toLocaleString()} ${names[kind]}${n === 1 ? '' : 's'}`;
}

export function CatalogDeletion({
  kind,
  ids,
  title,
  done,
}: {
  kind: Kind;
  ids: string[];
  title?: string;
  done?: () => void;
}) {
  const [review, setReview] = useState<string[] | null>(null);
  const navigate = useNavigate();
  const trigger = useRef<HTMLButtonElement>(null);
  return (
    <>
      <ActionButton
        ref={trigger}
        type="button"
        className={ui.secondary}
        disabled={!ids.length}
        onClick={() => setReview([...ids])}
      >
        {done ? 'Delete selected' : `Delete ${names[kind]}`}
      </ActionButton>
      {review && (
        <DeleteDialog
          kind={kind}
          ids={review}
          title={title}
          cancel={() => {
            setReview(null);
            trigger.current?.focus();
          }}
          done={() => {
            setReview(null);
            if (done) done();
            else navigate('/' + kind);
          }}
        />
      )}
    </>
  );
}

export function DeleteDialog({
  kind,
  ids,
  savedSelection,
  title,
  cancel,
  done,
}: {
  kind: Kind;
  ids: string[];
  savedSelection?: { selection_id: string; total: number } | null;
  title?: string;
  cancel: () => void;
  done: () => void;
}) {
  const selectionId = savedSelection?.selection_id;
  const selectedCount = savedSelection?.total ?? ids.length;
  const dialog = useRef<HTMLDialogElement>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const cancelButton = useRef<HTMLButtonElement>(null);
  const [reviewed, setReviewed] = useState(false);
  const [cascade, setCascade] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [retry, setRetry] = useState(0);
  const key = useRef('');
  const inFlight = useRef(false);
  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    cancelButton.current?.focus();
    return () => element?.close();
  }, []);
  useEffect(() => {
    let active = true;
    request<Preview>(endpoint + '/preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(deletionScope(kind, ids, cascade, selectionId)),
    })
      .then((result) => {
        if (!active) return;
        if (selectionId && result.counts.resources !== selectedCount) {
          throw new Error(
            'The selection count changed. Select the results again.'
          );
        }
        setPreview(result);
        if (
          cascade &&
          (!result.can_cascade ||
            !relatedKinds[kind].some((child) => result.counts[child] > 0))
        ) {
          changeMode(false);
          return;
        }
        setReviewed(true);
      })
      .catch((e: Error) => {
        if (active) {
          setPreview(null);
          setError(e.message);
        }
      });
    return () => {
      active = false;
    };
  }, [kind, ids, selectionId, selectedCount, retry, cascade]);
  function dismiss() {
    dialog.current?.close();
    cancel();
  }
  function changeMode(next: boolean) {
    setReviewed(false);
    setError('');
    key.current = '';
    setCascade(next);
  }
  const canConfirm =
    reviewed && preview !== null && (!cascade || preview.can_cascade);
  async function confirm() {
    if (!preview || !canConfirm || inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setError('');
    key.current ||= crypto.randomUUID();
    try {
      await request(endpoint, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-GEOMG-Request': '1',
          'Idempotency-Key': key.current,
        },
        body: JSON.stringify({
          ...deletionScope(kind, ids, cascade, selectionId),
          preview_hash: preview.preview_hash,
        }),
      });
      done();
    } catch (e) {
      setError((e as Error).message);
      if (
        e instanceof ApiError &&
        [
          'stale_preview',
          'stale_selection',
          'not_found',
          'open_tasks',
        ].includes(e.code)
      ) {
        setReviewed(false);
        setPreview(null);
        key.current = '';
      }
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }
  const singular = !savedSelection && selectedCount === 1;
  const selection = singular ? names[kind] : count(kind, selectedCount);
  const counts = preview?.counts ?? { sources: 0, sets: 0, resources: 0 };
  const related = relatedKinds[kind].filter((child) => counts[child] > 0);
  const relatedLabel = related
    .map((child) => count(child, counts[child]))
    .join(' and ');
  const relatedCount = related.reduce((sum, child) => sum + counts[child], 0);
  const total = selectedCount + relatedCount;
  const action =
    cascade && related.length
      ? `Delete ${total.toLocaleString()} records`
      : `Delete ${selection}`;
  const includesResources =
    kind === 'resources' || (cascade && related.includes('resources'));

  return (
    <dialog
      ref={dialog}
      className={ui.dialog}
      aria-labelledby="deletion-title"
      aria-describedby={
        singular ? 'deletion-target deletion-effect' : 'deletion-effect'
      }
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) dismiss();
      }}
    >
      <header className="flex items-start gap-3">
        <span className="flex size-11 shrink-0 items-center justify-center rounded-full bg-danger-soft text-danger">
          <svg
            aria-hidden="true"
            width="22"
            height="22"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.7"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <path d="M3.5 6.5h17M9 6.5v-2h6v2M6 6.5l.9 13a1.5 1.5 0 0 0 1.5 1.4h7.2a1.5 1.5 0 0 0 1.5-1.4l.9-13M10 10v7M14 10v7" />
          </svg>
        </span>
        <div className="min-w-0 self-center">
          <h2
            id="deletion-title"
            className="m-0 text-xl font-semibold tracking-tight"
          >
            Delete {singular ? `this ${selection}` : selection}?
          </h2>
          {savedSelection && (
            <p className="mt-1 mb-0 text-sm text-text-secondary">
              This includes all selected Resources across every page, even those
              ineligible for publication changes.
            </p>
          )}
          {singular && (
            <p
              id="deletion-target"
              className="mt-1 mb-0 text-sm font-medium text-text-secondary [overflow-wrap:anywhere]"
            >
              {title || ids[0]}
            </p>
          )}
        </div>
      </header>
      <div className="mt-5 grid gap-3 text-sm leading-6">
        <p id="deletion-effect" className="m-0">
          {singular && !cascade
            ? `This ${names[kind]} will be hidden from the catalog. GEOMG will retain its metadata.`
            : 'Deleted records will be hidden from the catalog. GEOMG will retain their metadata.'}
          {includesResources && ' Published Resources will be unpublished.'}
        </p>
        {preview &&
          relatedKinds[kind].length > 0 &&
          (related.length === 0 ? (
            <p className="m-0 text-text-secondary">
              {kind === 'sets'
                ? 'No Resources belong to '
                : 'No Sets or Resources belong to '}
              {singular ? `this ${names[kind]}` : `these ${names[kind]}s`}.
            </p>
          ) : preview.can_cascade ? (
            <label className="flex cursor-pointer items-start gap-3 rounded-lg border border-border-strong px-4 py-3 hover:border-control has-checked:border-danger has-checked:bg-danger-soft">
              <TextInput
                type="checkbox"
                checked={cascade}
                disabled={busy}
                onChange={(event) => changeMode(event.target.checked)}
                className="mt-1 accent-danger"
                aria-labelledby="deletion-scope-label"
                aria-describedby="deletion-scope-help"
              />
              <span>
                <span id="deletion-scope-label" className="block font-semibold">
                  Also delete {relatedLabel}
                </span>
                <span
                  id="deletion-scope-help"
                  className="mt-1 block text-sm font-normal text-text-secondary"
                >
                  {cascade
                    ? `${relatedCount === 1 ? 'This record is' : 'These records are'} included in this deletion.`
                    : `${relatedCount === 1 ? 'This record' : 'These records'} will stay in the catalog.`}
                </span>
              </span>
            </label>
          ) : (
            <p className="m-0 rounded-lg bg-surface-subtle px-4 py-3">
              {relatedLabel} will stay in the catalog. Your permissions allow
              deletion of the selected{' '}
              {singular ? names[kind] : names[kind] + 's'} only.
            </p>
          ))}
        {!reviewed && !error && (
          <p role="status" className="m-0 text-text-secondary">
            Checking affected records…
          </p>
        )}
        {reviewed && !!preview?.sets_with_open_tasks.length && (
          <div
            role="alert"
            className="rounded-lg border border-danger/30 bg-danger-soft px-4 py-3"
          >
            <p className="m-0 font-semibold">
              These Sets have open Tasks. Deletion will hide the Sets and their
              Tasks while preserving their history.
            </p>
            <ul className="mt-1 list-inside list-disc [overflow-wrap:anywhere]">
              {preview.sets_with_open_tasks.map((id) => (
                <li key={id}>{id}</li>
              ))}
            </ul>
          </div>
        )}
        {error && (
          <p role="alert" className="m-0 rounded-lg bg-danger-soft px-4 py-3">
            {error}
          </p>
        )}
      </div>
      <footer className="mt-5 flex flex-wrap justify-end gap-2 border-t border-border pt-4">
        <ActionButton
          ref={cancelButton}
          type="button"
          className={ui.secondary}
          disabled={busy}
          onClick={dismiss}
        >
          Cancel
        </ActionButton>
        {error && !preview ? (
          <ActionButton
            type="button"
            onClick={() => {
              setError('');
              setCascade(false);
              setRetry((value) => value + 1);
            }}
          >
            Review again
          </ActionButton>
        ) : (
          <ActionButton
            type="button"
            className="inline-flex min-h-10 items-center justify-center rounded-full bg-danger px-5 py-2 text-sm font-semibold text-white hover:brightness-90 disabled:opacity-50"
            disabled={!canConfirm || busy}
            onClick={confirm}
          >
            {busy ? 'Deleting…' : action}
          </ActionButton>
        )}
      </footer>
    </dialog>
  );
}
