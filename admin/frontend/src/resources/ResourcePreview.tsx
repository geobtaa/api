import { resourceApiPath } from '../urlIds';
import { useEffect, useId, useRef, useState } from 'react';
import { request } from '../api';
import type { GeoBlacklightSchemaAardvark } from 'ogm-viewer/lib';
import type { preparePreview } from './viewerRecord';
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
  const [preview, setPreview] = useState<ReturnType<typeof preparePreview>>();
  const [selected, setSelected] = useState<Record<string, string>>({});
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    Promise.all([
      request<GeoBlacklightSchemaAardvark>(
        `${resourceApiPath(id)}/metadata?version=${version}`,
        { signal }
      ),
      import('./viewerRecord'),
      import('ogm-viewer'),
    ])
      .then(([metadata, { preparePreview }]) => {
        if (!signal.aborted) setPreview(preparePreview(metadata));
      })
      .catch(() => {
        if (!signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [id, version]);

  useEffect(() => {
    if (!preview || !host.current) return;
    const viewer = document.createElement('ogm-viewer');
    viewer.setAttribute('theme', 'light');
    viewer.setAttribute('aria-label', 'Saved Resource OGM viewer');
    host.current.replaceChildren(viewer);
    Promise.resolve()
      .then(() => viewer.loadRecord(preview.record(selected)))
      .catch(() => {
        if (viewer.isConnected) setFailed(true);
      });
    return () => viewer.remove();
  }, [preview, selected]);

  if (failed)
    return (
      <p className="p-4" role="alert">
        Preview could not load. Close and reopen the viewer to retry.
      </p>
    );
  if (!preview)
    return (
      <p className="p-4" role="status">
        Loading preview…
      </p>
    );
  return (
    <>
      {preview.choices.length > 0 && (
        <div className="flex flex-wrap gap-3 border-b border-border px-4 py-2">
          {preview.choices.map(({ uri, name, links }) => (
            <label key={uri} className={ui.field}>
              {name}
              <select
                className={ui.input}
                value={selected[uri] ?? links[0].url}
                onChange={(event) =>
                  setSelected({ ...selected, [uri]: event.target.value })
                }
              >
                {links.map(({ url, label }, index) => (
                  <option key={url} value={url}>
                    {index + 1}. {label || url}
                  </option>
                ))}
              </select>
            </label>
          ))}
        </div>
      )}
      <div
        ref={host}
        className="min-h-0 flex-1 [&_ogm-viewer]:block [&_ogm-viewer]:size-full"
      />
    </>
  );
}
