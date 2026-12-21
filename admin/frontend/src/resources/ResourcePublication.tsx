import { useRef } from 'react';
import { ActionButton } from '../ui/controls';
import { ui } from '../ui/styles';
import type { ResourceDetailData } from './ResourceEditor';

const projectionMessages = {
  pending: 'Updating the Geoportal…',
  live: 'Live on the Geoportal',
  removed: 'Removed from the Geoportal',
};

export function ResourcePublication({
  item,
  dirty,
  disabled,
  confirm,
}: {
  item: ResourceDetailData;
  dirty: boolean;
  disabled: boolean;
  confirm: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const publish = item.publication_target === 'published';
  const action = publish ? 'Publish' : 'Unpublish';
  return (
    <div className="flex flex-wrap items-center gap-3 border-b border-border px-4 py-3 text-sm">
      <span className="font-semibold">Publication</span>
      <span
        className={
          item.publication_state === 'published' ? ui.activeBadge : ui.badge
        }
      >
        {item.publication_state}
      </span>
      <span className="text-text-secondary" aria-live="polite">
        {item.publication_blocker ||
          (dirty
            ? 'Save your changes first.'
            : item.projection_status &&
              projectionMessages[item.projection_status])}
      </span>
      {item.publication_target && (
        <>
          <ActionButton
            className={`ml-auto ${publish ? ui.primary : ui.secondary}`}
            disabled={disabled || dirty}
            aria-haspopup="dialog"
            onClick={() => dialog.current?.showModal()}
          >
            {action}
          </ActionButton>
          <dialog
            ref={dialog}
            aria-labelledby="publication-heading"
            className={ui.dialog}
          >
            <h2 id="publication-heading">{action} this Resource?</h2>
            <p className="font-semibold [overflow-wrap:anywhere]">
              {String(item.metadata.dct_title_s || item.id)}
            </p>
            <p>
              {publish
                ? 'The saved metadata will appear in Geoportal search results and on a public Resource page.'
                : 'The Geoportal will remove this Resource from search results and take down its public page. You can still edit it in GEOMG.'}
            </p>
            <div className={ui.actions}>
              <ActionButton onClick={() => dialog.current?.close()}>
                Cancel
              </ActionButton>
              <ActionButton
                className={ui.primary}
                disabled={disabled || dirty}
                onClick={() => {
                  dialog.current?.close();
                  confirm();
                }}
              >
                Confirm {action.toLowerCase()}
              </ActionButton>
            </div>
          </dialog>
        </>
      )}
    </div>
  );
}
