import { useEffect, useRef, useState } from 'react';
import { request } from '../api';
import { ActionButton, SelectControl } from '../ui/controls';
import { ui } from '../ui/styles';
import { publicationActions, type PublicationState } from './publication';

type Summary = {
  counts: Partial<Record<PublicationState, number>>;
  excluded: number;
  revision: string;
};
type Result = { target: PublicationState; changed: number };

export function GroupPublication({
  url,
  scope,
  onChanged,
  onClose,
}: {
  url: string;
  scope: string;
  onChanged?: (message: string) => void;
  onClose?: () => void;
}) {
  const [summary, setSummary] = useState<Summary | null>(null);
  const [target, setTarget] = useState<PublicationState | ''>('');
  const [busy, setBusy] = useState(false);
  const [retry, setRetry] = useState(0);
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const receipt = useRef<{ body: string; key: string } | null>(null);
  useEffect(() => {
    let active = true;
    request<Summary>(url)
      .then((result) => {
        if (active) setSummary(result);
      })
      .catch((e: Error) => {
        if (active) setError(e.message);
      });
    return () => {
      active = false;
    };
  }, [url, retry]);

  function refresh() {
    setTarget('');
    setError('');
    setSummary(null);
    setRetry((v) => v + 1);
  }
  const counts = summary?.counts ?? {};
  const total =
    (counts.published ?? 0) + (counts.unpublished ?? 0) + (counts.draft ?? 0);
  const affected = target ? total - (counts[target] ?? 0) : 0;
  async function change() {
    if (!summary || !target || !affected || busy) return;
    const body = JSON.stringify({ target, revision: summary.revision });
    if (receipt.current?.body !== body)
      receipt.current = { body, key: crypto.randomUUID() };
    setBusy(true);
    setStatus('');
    setError('');
    try {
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
      setStatus(message);
      onChanged?.(message);
      if (!onClose) refresh();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section
      className="mb-4 w-full rounded-lg border border-border bg-surface p-4 text-sm shadow-xs"
      aria-label="Resource publication"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <strong>Publication · {scope}</strong>
          {summary && (
            <div className="mt-1 text-text-secondary">
              {(counts.draft ?? 0).toLocaleString()} draft ·{' '}
              {(counts.published ?? 0).toLocaleString()} published ·{' '}
              {(counts.unpublished ?? 0).toLocaleString()} unpublished
              {summary.excluded > 0 && (
                <> · {summary.excluded.toLocaleString()} ineligible</>
              )}
            </div>
          )}
          {!summary && !error && <span role="status"> Loading counts…</span>}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {summary && total > 0 && (
            <>
              <label>
                <span className="sr-only">New publication state</span>
                <SelectControl
                  value={target}
                  disabled={busy}
                  onChange={(e) =>
                    setTarget(e.target.value as PublicationState | '')
                  }
                >
                  <option value="">Change state…</option>
                  <option value="draft" disabled={counts.draft === total}>
                    Draft
                  </option>
                  <option
                    value="published"
                    disabled={counts.published === total}
                  >
                    Published
                  </option>
                  <option
                    value="unpublished"
                    disabled={counts.unpublished === total}
                  >
                    Unpublished
                  </option>
                </SelectControl>
              </label>
              {target && (
                <ActionButton
                  className={ui.primary}
                  disabled={busy || !affected}
                  onClick={change}
                >
                  {busy
                    ? 'Saving…'
                    : publicationActions[target] +
                      ' (' +
                      affected.toLocaleString() +
                      ')'}
                </ActionButton>
              )}
            </>
          )}
          {onClose ? (
            <ActionButton disabled={busy} onClick={onClose}>
              Close
            </ActionButton>
          ) : (
            <ActionButton
              className={ui.textAction}
              disabled={busy}
              onClick={refresh}
            >
              Refresh counts
            </ActionButton>
          )}
        </div>
      </div>
      {status && (
        <p className="mt-2" role="status">
          {status}
        </p>
      )}
      {error && (
        <p className="mt-2 text-danger" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
