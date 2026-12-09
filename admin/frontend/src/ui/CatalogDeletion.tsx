import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router';
import { ApiError, request } from '../api';
import { ActionButton } from './controls';
import { ui } from './styles';

type Kind = 'sources' | 'sets' | 'resources';
type Preview = {
  counts: Record<Kind, number>;
  can_cascade: boolean;
  preview_hash: string;
};
const names = { sources: 'Source', sets: 'Set', resources: 'Resource' };
const endpoint = '/api/v1/admin/catalog-deletions';

function count(kind: Kind, n: number) {
  return `${n.toLocaleString()} ${names[kind]}${n === 1 ? '' : 's'}`;
}

export function CatalogDeletion({
  kind,
  ids,
  done,
}: {
  kind: Kind;
  ids: string[];
  done?: () => void;
}) {
  const [review, setReview] = useState<string[] | null>(null);
  const navigate = useNavigate();
  return (
    <>
      <ActionButton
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
          cancel={() => setReview(null)}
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

function DeleteDialog({
  kind,
  ids,
  cancel,
  done,
}: {
  kind: Kind;
  ids: string[];
  cancel: () => void;
  done: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [cascade, setCascade] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [retry, setRetry] = useState(0);
  const key = useRef('');
  const inFlight = useRef(false);
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  useEffect(() => {
    let active = true;
    request<Preview>(endpoint + '/preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ kind, ids }),
    })
      .then((result) => {
        if (active) setPreview(result);
      })
      .catch((e: Error) => {
        if (active) setError(e.message);
      });
    return () => {
      active = false;
    };
  }, [kind, ids, retry]);
  async function confirm() {
    if (!preview || inFlight.current) return;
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
          kind,
          ids,
          cascade,
          preview_hash: preview.preview_hash,
        }),
      });
      done();
    } catch (e) {
      setError((e as Error).message);
      if (
        e instanceof ApiError &&
        ['stale_preview', 'not_found'].includes(e.code)
      ) {
        setPreview(null);
        setCascade(false);
        key.current = '';
      }
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }
  const children =
    preview &&
    (kind === 'sources'
      ? (['sets', 'resources'] as const)
      : kind === 'sets'
        ? (['resources'] as const)
        : []);
  return (
    <dialog
      ref={dialog}
      className={ui.dialog}
      aria-labelledby="deletion-title"
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) cancel();
      }}
    >
      <h2 id="deletion-title">Delete {count(kind, ids.length)}?</h2>
      {preview && (
        <>
          {children && children.length > 0 && (
            <fieldset disabled={busy}>
              <legend>
                Related records:{' '}
                {children
                  .map((child) => count(child, preview.counts[child]))
                  .join(', ')}
              </legend>
              <label>
                <input
                  type="radio"
                  name="delete-mode"
                  checked={!cascade}
                  onChange={() => {
                    setCascade(false);
                    key.current = '';
                  }}
                />{' '}
                Delete selected {kind} only
              </label>
              <label>
                <input
                  type="radio"
                  name="delete-mode"
                  disabled={!preview.can_cascade}
                  checked={cascade}
                  onChange={() => {
                    setCascade(true);
                    key.current = '';
                  }}
                />{' '}
                Delete selected {kind} and their related records
              </label>
              {!preview.can_cascade && (
                <p>
                  Deleting related records requires permission for each record
                  type.
                </p>
              )}
            </fieldset>
          )}
          <p>
            Deleted records will be hidden from the catalog. Their metadata will
            be retained.
          </p>
        </>
      )}
      {!preview && !error && <p role="status">Counting affected records…</p>}
      {error && <p role="alert">{error}</p>}
      <div className={ui.actions}>
        <ActionButton
          type="button"
          className={ui.secondary}
          disabled={busy}
          onClick={cancel}
        >
          Cancel
        </ActionButton>
        {error && !preview && (
          <ActionButton
            type="button"
            onClick={() => {
              setError('');
              setRetry(retry + 1);
            }}
          >
            Review again
          </ActionButton>
        )}
        <ActionButton
          type="button"
          className={ui.primary}
          disabled={!preview || busy}
          onClick={confirm}
        >
          {busy ? 'Deleting…' : 'Confirm deletion'}
        </ActionButton>
      </div>
    </dialog>
  );
}
