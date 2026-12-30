import { useEffect, useId, useRef } from 'react';
import { ActionButton } from '../ui/controls';
import { ui } from '../ui/styles';
import {
  affectedCount,
  publicationActions,
  type PublicationAction,
  type PublicationSummary,
} from './publication';

export function PublicationDialog({
  scope,
  summary,
  target,
  cancel,
  confirm,
}: {
  scope: string;
  summary?: PublicationSummary;
  target: PublicationAction;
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

  const affected = summary ? affectedCount(summary, target) : 1;
  const unchanged = summary
    ? Object.values(summary.counts).reduce(
        (sum, count) => sum + count,
        summary.excluded
      ) - affected
    : 0;
  const resources = `${affected.toLocaleString()} ${affected === 1 ? 'Resource' : 'Resources'}`;
  const action =
    target === 'restore'
      ? `Restore ${resources} to Draft`
      : target === 'draft'
        ? `Move ${resources} to draft`
        : `${publicationActions[target]} ${resources}`;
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
              <dt>
                {target === 'restore'
                  ? 'Retired Resources to restore'
                  : target === 'published'
                    ? 'Will publish if complete'
                    : 'Will change'}
              </dt>
              <dd>{affected.toLocaleString()}</dd>
            </div>
            {target === 'restore' ? (
              <div>
                <dt>Will stay unchanged</dt>
                <dd>{unchanged.toLocaleString()}</dd>
              </div>
            ) : (
              <>
                <div>
                  <dt>Already {target}</dt>
                  <dd>{(summary.counts[target] ?? 0).toLocaleString()}</dd>
                </div>
                <div>
                  <dt>
                    {summary.restorable > 0 &&
                    summary.restorable === summary.excluded
                      ? 'Retired (excluded)'
                      : 'Ineligible'}
                  </dt>
                  <dd>{summary.excluded.toLocaleString()}</dd>
                </div>
              </>
            )}
          </dl>
        )}
        {target !== 'restore' && !!summary?.excluded && (
          <ul className="mb-4 list-disc pl-5 text-text-secondary">
            {Object.entries(summary.exclusion_reasons).map(
              ([reason, count]) => (
                <li key={reason}>
                  {count.toLocaleString()} · {reason}
                </li>
              )
            )}
          </ul>
        )}
        <p>
          {target === 'restore'
            ? 'Only retired Resources will return to Draft. Anyone with a direct link can view them again. They stay out of ordinary Geoportal search.'
            : target === 'published'
              ? 'Published Resources appear in Geoportal search unless suppressed. Access rights stay the same. Resources missing required metadata stay unchanged and are listed afterward.'
              : 'These Resources will be hidden from Geoportal search. Anyone with a direct link can still view them.'}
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
