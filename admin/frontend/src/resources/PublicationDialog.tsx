import { useEffect, useId, useRef } from 'react';
import { ActionButton } from '../ui/controls';
import { ui } from '../ui/styles';
import { affectedCount, type PublicationSummary } from './publication';

export function PublicationDialog({
  scope,
  summary,
  cancel,
  confirm,
}: {
  scope: string;
  summary?: PublicationSummary;
  cancel: () => void;
  confirm: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const cancelButton = useRef<HTMLButtonElement>(null);
  const heading = useId();
  const description = useId();
  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    cancelButton.current?.focus();
    return () => element?.close();
  }, []);

  function dismiss() {
    dialog.current?.close();
    cancel();
  }

  const affected = summary ? affectedCount(summary, 'restore') : 1;
  const unchanged = summary
    ? Object.values(summary.counts).reduce(
        (sum, count) => sum + count,
        summary.excluded
      ) - affected
    : 0;
  const resources = `${affected.toLocaleString()} ${affected === 1 ? 'Resource' : 'Resources'}`;
  const action = `Restore ${resources} to Draft`;
  return (
    <dialog
      ref={dialog}
      aria-labelledby={heading}
      aria-describedby={description}
      className={ui.dialog}
      onCancel={(event) => {
        event.preventDefault();
        dismiss();
      }}
    >
      <h2 id={heading}>{action}?</h2>
      <div id={description} className="text-sm leading-6">
        <p className="font-medium [overflow-wrap:anywhere]">{scope}</p>
        {summary && (
          <dl className="my-4 divide-y divide-border rounded-lg border border-border bg-surface-subtle px-4 tabular-nums [&>div]:flex [&>div]:justify-between [&>div]:py-2">
            <div className="font-semibold">
              <dt>Retired Resources to restore</dt>
              <dd>{affected.toLocaleString()}</dd>
            </div>
            <div>
              <dt>Will stay unchanged</dt>
              <dd>{unchanged.toLocaleString()}</dd>
            </div>
          </dl>
        )}
        <p>
          Only retired Resources will return to Draft. Anyone with a direct link
          can view them again. They stay out of ordinary Geoportal search.
        </p>
      </div>
      <div className={ui.actions + ' justify-end'}>
        <ActionButton type="button" ref={cancelButton} onClick={dismiss}>
          Cancel
        </ActionButton>
        <ActionButton
          type="button"
          className={ui.primary}
          disabled={!affected}
          onClick={confirm}
        >
          {action}
        </ActionButton>
      </div>
    </dialog>
  );
}
