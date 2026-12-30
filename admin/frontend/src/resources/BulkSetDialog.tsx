import { withReport } from './ExclusionReport';
import { useEffect, useRef, useState } from 'react';
import { request } from '../api';
import { ActionButton } from '../ui/controls';
import { ui } from '../ui/styles';
import { SetPicker } from './ResourceSetField';
import {
  describeSetChange,
  plural,
  type GroupAssociationResult,
} from './resourceSet';
import type { SavedSelection } from './ResourceSelections';

/** Choose a destination Set (or none) for a saved selection; no confirmation step. */
export function BulkSetDialog({
  count,
  getSelection,
  cancel,
  done,
}: {
  count: number;
  getSelection: () => Promise<SavedSelection>;
  cancel: () => void;
  done: (message: React.ReactNode) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const key = useRef<{ target: string | null; key: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  // A move must use an existing snapshot, even if the initial request failed.
  const [selectionId, setSelectionId] = useState<string | null>(null);
  const snapshot = useRef(getSelection);
  function loadSelection() {
    snapshot
      .current()
      .then((selection) => setSelectionId(selection.selection_id))
      .catch((e: Error) => setError(e.message));
  }
  useEffect(() => {
    const element = dialog.current;
    element?.showModal?.();
    loadSelection();
    return () => element?.close?.();
  }, []);
  async function move(target: string | null, title: string | null) {
    if (busy || !selectionId) return;
    setBusy(true);
    setError('');
    if (key.current?.target !== target)
      key.current = { target, key: crypto.randomUUID() };
    try {
      const result = await request<GroupAssociationResult>(
        `/api/v1/admin/resources/selections/${selectionId}/set`,
        {
          method: 'PUT',
          headers: {
            'Content-Type': 'application/json',
            'X-GEOMG-Request': '1',
            'Idempotency-Key': key.current.key,
          },
          body: JSON.stringify({ target_set_id: target }),
        }
      );
      done(withReport(describeSetChange(result, title), result.report_url));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <dialog
      ref={dialog}
      className={ui.dialog}
      aria-labelledby="bulk-set-title"
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) cancel();
      }}
    >
      <h2 id="bulk-set-title" className="mb-2 text-lg font-semibold">
        Change Set for {plural(count)}
      </h2>
      <p className="mb-4 text-sm text-text-secondary">
        Resource IDs, metadata and publication state stay the same. Resources
        changed since selection or awaiting a file attachment are skipped and
        listed.
      </p>
      <SetPicker
        disabled={busy || !selectionId}
        label="Move to Set"
        onChoose={(choice) => void move(choice.set_id, choice.title)}
      />
      {!selectionId && !error && <p role="status">Saving selection…</p>}
      {busy && <p role="status">Saving…</p>}
      {error && (
        <p role="alert" className="text-danger">
          {error}
        </p>
      )}
      <div className={ui.actions}>
        {!selectionId && error && (
          <ActionButton
            className={ui.secondary}
            onClick={() => {
              setError('');
              loadSelection();
            }}
          >
            Retry selection
          </ActionButton>
        )}
        <ActionButton
          className={ui.secondary}
          disabled={busy || !selectionId}
          onClick={() => void move(null, null)}
        >
          Remove from Sets
        </ActionButton>
        <ActionButton
          className={ui.textAction}
          disabled={busy}
          onClick={cancel}
        >
          Cancel
        </ActionButton>
      </div>
    </dialog>
  );
}
