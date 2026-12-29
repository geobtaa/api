import { useEffect, useRef, useState } from 'react';
import { ApiError, request } from '../api';
import { PublicationDialog } from './PublicationDialog';
import { ActionButton, SelectControl } from '../ui/controls';
import { ui } from '../ui/styles';
import {
  affectedCount,
  excludedLabel,
  useGroupPublicationChange,
  type PublicationSummary,
  publicationActions,
  type PublicationAction,
} from './publication';

export function GroupPublication({
  url,
  scope,
  onChanged,
}: {
  url: string;
  scope: string;
  onChanged?: (message: string) => void;
}) {
  const [summary, setSummary] = useState<PublicationSummary | null>(null);
  const [target, setTarget] = useState<PublicationAction | ''>('');
  const [busy, setBusy] = useState(false);
  const [review, setReview] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const [retry, setRetry] = useState(0);
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const saveGroup = useGroupPublicationChange();
  useEffect(() => {
    let active = true;
    request<PublicationSummary>(url)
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
  const affected = summary && target ? affectedCount(summary, target) : 0;
  async function change() {
    if (!summary || !target || !affected || busy) return;
    setReview(false);
    setBusy(true);
    setStatus('');
    setError('');
    try {
      const message = await saveGroup(url, summary.revision, target);
      setStatus(message);
      onChanged?.(message);
      refresh();
    } catch (e) {
      if (e instanceof ApiError && e.code === 'stale_preview') {
        setTarget('');
        setSummary(null);
      }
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
                <>
                  {' '}
                  · {summary.excluded.toLocaleString()} {excludedLabel(summary)}
                </>
              )}
              {Object.entries(summary.exclusion_reasons ?? {}).map(
                ([reason, count]) => (
                  <div key={reason}>
                    {count.toLocaleString()} · {reason}
                  </div>
                )
              )}
            </div>
          )}
          {!summary && !error && <span role="status"> Loading counts…</span>}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {summary && (total > 0 || summary.restorable > 0) && (
            <>
              <label>
                <span className="sr-only">New publication state</span>
                <SelectControl
                  value={target}
                  disabled={busy}
                  onChange={(e) =>
                    setTarget(e.target.value as PublicationAction | '')
                  }
                >
                  <option value="">Change state…</option>
                  <option
                    value="draft"
                    disabled={!total || counts.draft === total}
                  >
                    Draft
                  </option>
                  <option
                    value="published"
                    disabled={!total || counts.published === total}
                  >
                    Published
                  </option>
                  <option
                    value="unpublished"
                    disabled={!total || counts.unpublished === total}
                  >
                    Unpublished
                  </option>
                  {summary.restorable > 0 && (
                    <option value="restore">Restore to Draft</option>
                  )}
                </SelectControl>
              </label>
              {target && (
                <ActionButton
                  ref={trigger}
                  className={ui.primary}
                  disabled={busy || !affected}
                  onClick={() =>
                    target === 'restore' ? setReview(true) : void change()
                  }
                >
                  {busy
                    ? 'Saving…'
                    : (target === 'restore'
                        ? 'Restore to Draft'
                        : publicationActions[target]) +
                      ' (' +
                      affected.toLocaleString() +
                      ')'}
                </ActionButton>
              )}
            </>
          )}
          <ActionButton
            className={ui.textAction}
            disabled={busy}
            onClick={refresh}
          >
            Refresh counts
          </ActionButton>
        </div>
      </div>
      {review && summary && target && (
        <PublicationDialog
          scope={scope}
          summary={summary}
          cancel={() => {
            setReview(false);
            trigger.current?.focus();
          }}
          confirm={change}
        />
      )}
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
