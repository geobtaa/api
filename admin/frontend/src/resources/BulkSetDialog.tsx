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
  done: (message: string) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const key = useRef<{ target: string | null; key: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    const element = dialog.current;
    element?.showModal?.();
    return () => element?.close?.();
  }, []);
  async function move(target: string | null, title: string | null) {
    if (busy) return;
    setBusy(true);
    setError('');
    if (key.current?.target !== target)
      key.current = { target, key: crypto.randomUUID() };
    try {
      const saved = await getSelection();
      const result = await request<GroupAssociationResult>(
        `/api/v1/admin/resources/selections/${saved.selection_id}/set`,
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
      done(describeSetChange(result, title));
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
        changed since selection or with active jobs are skipped and listed.
      </p>
      <SetPicker
        disabled={busy}
        label="Move to Set"
        onChoose={(choice) => void move(choice.set_id, choice.title)}
      />
      {busy && <p role="status">Saving…</p>}
      {error && (
        <p role="alert" className="text-danger">
          {error}
        </p>
      )}
      <div className={ui.actions}>
        <ActionButton
          className={ui.secondary}
          disabled={busy}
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
