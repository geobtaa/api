import { useId, useRef, useState, useEffect } from 'react';
import { sha256 } from '@noble/hashes/sha2.js';
import { bytesToHex } from '@noble/hashes/utils.js';
import { fileSize } from './files';
import { ui } from '../ui/styles';
import { mutate, errorMessage, type Asset, type Options } from './api';

type Form = { url: string; fields: Record<string, string> };
async function checksum(file: File, signal: AbortSignal) {
  const hash = sha256.create();
  for (let offset = 0; offset < file.size; offset += 1024 * 1024) {
    signal.throwIfAborted();
    hash.update(
      new Uint8Array(
        await file.slice(offset, offset + 1024 * 1024).arrayBuffer()
      )
    );
  }
  return bytesToHex(hash.digest());
}
function transfer(
  form: Form,
  file: File,
  signal: AbortSignal,
  progress: (percent: number) => void
) {
  return new Promise<void>((resolve, reject) => {
    signal.throwIfAborted();
    const xhr = new XMLHttpRequest();
    const data = new FormData();
    Object.entries(form.fields).forEach(([k, v]) => data.append(k, v));
    data.append('file', file);
    xhr.open('POST', form.url);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) progress(Math.round((100 * e.loaded) / e.total));
    };
    const abort = () => xhr.abort();
    signal.addEventListener('abort', abort, { once: true });
    xhr.onloadend = () => signal.removeEventListener('abort', abort);
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300
        ? resolve()
        : reject(new Error('Object storage rejected the upload.'));
    xhr.onabort = () => reject(new Error('Upload cancelled.'));
    xhr.onerror = () =>
      reject(new Error('Transfer interrupted. Retry this selection.'));
    xhr.send(data);
  });
}
export function Uploads({
  options,
  rid,
  onChange,
}: {
  options: Options;
  rid?: string;
  onChange: () => void;
}) {
  const [files, setFiles] = useState<
    { file: File; key: string; error?: string }[]
  >([]);
  const limitId = useId();
  const maxBytes = options.max_upload_bytes;
  const limitText =
    maxBytes % 1024 ** 2 === 0
      ? `${maxBytes / 1024 ** 2} MiB`
      : `${maxBytes?.toLocaleString()} bytes`;
  const picker = useRef<HTMLInputElement>(null);
  const dragDepth = useRef(0);
  const [dragging, setDragging] = useState(false);
  const [sid, setSid] = useState(
    options.personal_inbox ? '' : (options.sets[0]?.set_id ?? '')
  );
  const [kind, setKind] = useState('download');
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  function addFiles(selection: File[]) {
    if (busy || !selection.length) return;
    const tooLarge = selection.filter((file) => file.size > maxBytes);
    const additions = selection
      .filter((file) => maxBytes == null || file.size <= maxBytes)
      .map((file) => ({
        file,
        key: crypto.randomUUID(),
      }));
    setFiles((current) => [...current, ...additions]);
    setStatus(
      tooLarge.length
        ? `Skipped ${tooLarge.map((file) => file.name).join(', ')}. Maximum size is ${limitText} per file.`
        : ''
    );
  }

  async function uploadOne(file: File, key: string, signal: AbortSignal) {
    setStatus('Checking ' + file.name);
    const sum = await checksum(file, signal);
    const { form } = await mutate<{ form: Form | null }>(
      '/uploads',
      {
        filename: file.name,
        ...(rid ? { resource_id: rid } : { set_id: sid || null }),
        byte_count: file.size,
        sha256: sum,
      },
      'POST',
      key,
      signal
    );
    if (form)
      await transfer(form, file, signal, (p) =>
        setStatus(file.name + ' · ' + p + '% uploaded')
      );
    setStatus('Verifying ' + file.name);
    let asset: Asset | null;
    do {
      signal.throwIfAborted();
      asset = await mutate<Asset | null>(
        '/uploads/' + key + '/verify',
        {},
        'POST',
        undefined,
        signal
      );
      if (!asset) await new Promise((resolve) => setTimeout(resolve, 3000));
    } while (!asset);
    if (rid && asset.resource_id !== rid)
      await mutate(
        '/' + key,
        {
          revision: asset.revision,
          resource_id: rid,
          title: asset.title,
          reference_type: kind,
        },
        'PATCH',
        undefined,
        signal
      );
  }

  async function submit() {
    let failed = 0;
    setFiles((current) => current.map(({ file, key }) => ({ file, key })));
    const abort = new AbortController();
    controller.current = abort;
    setBusy(true);
    try {
      for (const { file, key } of files) {
        try {
          await uploadOne(file, key, abort.signal);
        } catch (error) {
          if (abort.signal.aborted) throw error;
          failed++;
          setFiles((rest) =>
            rest.map((item) =>
              item.key === key ? { ...item, error: errorMessage(error) } : item
            )
          );
          continue;
        }
        setFiles((rest) => rest.filter((item) => item.key !== key));
        onChange();
      }
      setStatus(
        failed
          ? `${files.length - failed} of ${files.length} uploaded. Review the remaining files and retry.`
          : rid
            ? 'Files attached.'
            : 'Files added to the inbox.'
      );
    } catch (e) {
      setStatus(
        abort.signal.aborted
          ? 'Transfer cancelled. Completed files are available in Assets.'
          : errorMessage(e)
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <details className="asset-upload">
      <summary>{rid ? 'Upload to this Resource' : 'Add asset'}</summary>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <fieldset disabled={busy} className="asset-upload-fields">
          <p className="asset-upload-destination">
            {rid
              ? 'Files will be attached to this Resource.'
              : sid && options.personal_inbox
                ? 'Staff with access to the selected Set can see these files.'
                : 'Files go to your private inbox. You can attach them to a Resource later.'}
          </p>
          {!rid && options.sets.length > (options.personal_inbox ? 0 : 1) && (
            <label className={ui.field}>
              Private inbox
              <select value={sid} onChange={(e) => setSid(e.target.value)}>
                {options.personal_inbox && <option value="">My inbox</option>}
                {options.sets.map((s) => (
                  <option key={s.set_id} value={s.set_id}>
                    {s.title}
                  </option>
                ))}
              </select>
            </label>
          )}
          {rid && (
            <label className={ui.field}>
              Reference type
              <select value={kind} onChange={(e) => setKind(e.target.value)}>
                {options.types.map((t) => (
                  <option key={t}>{t}</option>
                ))}
              </select>
            </label>
          )}
          <div
            className={'asset-dropzone' + (dragging ? ' is-dragging' : '')}
            role="group"
            aria-label="File drop area"
            onDragEnter={(event) => {
              if (!event.dataTransfer.types.includes('Files')) return;
              event.preventDefault();
              if (!busy) {
                dragDepth.current++;
                setDragging(true);
              }
            }}
            onDragOver={(event) => {
              if (!event.dataTransfer.types.includes('Files')) return;
              event.preventDefault();
              event.dataTransfer.dropEffect = busy ? 'none' : 'copy';
            }}
            onDragLeave={(event) => {
              if (!event.dataTransfer.types.includes('Files')) return;
              dragDepth.current = Math.max(0, dragDepth.current - 1);
              if (!dragDepth.current) setDragging(false);
            }}
            onDrop={(event) => {
              event.preventDefault();
              dragDepth.current = 0;
              setDragging(false);
              if (busy) return;
              const dropped = Array.from(event.dataTransfer.files);
              addFiles(dropped);
            }}
          >
            <span className="asset-drop-icon" aria-hidden="true">
              ↑
            </span>
            <strong>
              {dragging ? 'Release to add files' : 'Drag and drop files here'}
            </strong>
            <span className="asset-drop-or">or</span>
            <div className="asset-picker-control">
              <button
                aria-describedby={maxBytes != null ? limitId : undefined}
                className="asset-choose-files"
                type="button"
                onClick={() => picker.current?.click()}
              >
                Choose files
              </button>
              {maxBytes != null && (
                <small id={limitId}>{limitText} per file</small>
              )}
            </div>
            <input
              ref={picker}
              type="file"
              multiple
              hidden
              aria-label="Files"
              onChange={(event) => {
                addFiles(Array.from(event.currentTarget.files ?? []));
                event.currentTarget.value = '';
              }}
            />
          </div>
          {files.length > 0 && (
            <ul className="asset-selection" aria-label="Selected files">
              {files.map(({ file, key, error }) => (
                <li key={key}>
                  <span>
                    {file.name}
                    {error && <small role="alert"> — {error}</small>}
                  </span>
                  <small>{fileSize(file.size)}</small>
                  <button
                    type="button"
                    aria-label={'Remove ' + file.name}
                    onClick={() =>
                      setFiles((current) =>
                        current.filter((item) => item.key !== key)
                      )
                    }
                  >
                    Remove
                  </button>
                </li>
              ))}
            </ul>
          )}
        </fieldset>
        <div className="asset-upload-footer">
          <p role="status">
            {status ||
              (files.length > 0 &&
                `${files.length} ${files.length === 1 ? 'file' : 'files'} selected`) ||
              ''}
          </p>
          {busy ? (
            <button
              type="button"
              className={ui.secondary}
              onClick={() => controller.current?.abort()}
            >
              Cancel transfer
            </button>
          ) : (
            files.length > 0 && (
              <button
                className={ui.primary}
                disabled={!rid && !sid && !options.personal_inbox}
              >
                Upload {files.length === 1 ? '1 file' : `${files.length} files`}
              </button>
            )
          )}
        </div>
      </form>
    </details>
  );
}
