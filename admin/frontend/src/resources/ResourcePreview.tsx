import { resourceApiPath } from '../urlIds';
import { useEffect, useId, useRef, useState } from 'react';
import { appUrl } from '../api';
import { ActionButton } from '../ui/controls';
import { ui } from '../ui/styles';

export function ResourcePreview({
  id,
  version,
}: {
  id: string;
  version: number;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);
  const heading = useId();
  const description = useId();
  return (
    <>
      <ActionButton
        type="button"
        aria-haspopup="dialog"
        className={ui.primary}
        onClick={() => {
          dialog.current?.showModal();
          setOpen(true);
        }}
      >
        <svg
          aria-hidden="true"
          width="18"
          height="18"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
        >
          <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z" />
          <circle cx="12" cy="12" r="3" />
        </svg>
        OGM Viewer
      </ActionButton>
      <dialog
        ref={dialog}
        aria-labelledby={heading}
        aria-describedby={description}
        closedby="any"
        onClose={() => setOpen(false)}
        className="resource-preview m-auto h-[90dvh] w-[calc(100%-2rem)] max-w-6xl overflow-hidden rounded-xl border border-border bg-surface text-text-primary shadow-xl backdrop:bg-primary-dark/60 open:flex open:flex-col"
      >
        <header className="flex items-center justify-between gap-3 border-b border-border px-4 py-3">
          <div>
            <h2 id={heading} className="mb-0">
              OGM Viewer
            </h2>
            <p id={description} className="mb-0 text-sm text-text-secondary">
              Showing the last saved version.
            </p>
          </div>
          <ActionButton type="button" onClick={() => dialog.current?.close()}>
            Close
          </ActionButton>
        </header>
        {open && <Viewer key={`${id}:${version}`} id={id} version={version} />}
      </dialog>
    </>
  );
}

function Viewer({ id, version }: { id: string; version: number }) {
  const host = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    const container = host.current;
    import('ogm-viewer')
      .then(() => {
        if (!active || !container) return;
        const viewer = document.createElement('ogm-viewer');
        viewer.setAttribute(
          'record-url',
          `${appUrl(resourceApiPath(id))}/metadata?${new URLSearchParams({ version: String(version) })}`
        );
        viewer.setAttribute('theme', 'light');
        viewer.setAttribute('aria-label', 'Saved Resource OGM viewer');
        container.replaceChildren(viewer);
      })
      .catch(() => {
        if (active) setFailed(true);
      });
    return () => {
      active = false;
      container?.replaceChildren();
    };
  }, [id, version]);
  if (failed)
    return (
      <p className="p-4" role="alert">
        Preview could not load. Close and reopen the viewer to retry.
      </p>
    );
  return (
    <div
      ref={host}
      className="min-h-0 flex-1 [&_ogm-viewer]:block [&_ogm-viewer]:size-full"
    />
  );
}
