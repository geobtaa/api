import { useRef, useState, useEffect } from 'react';
import { sha256 } from '@noble/hashes/sha2.js';
import { bytesToHex } from '@noble/hashes/utils.js';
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
  const [files, setFiles] = useState<{ file: File; key: string }[]>([]);
  const [sid, setSid] = useState(options.sets[0]?.set_id ?? '');
  const [kind, setKind] = useState('download');
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  async function submit() {
    const abort = new AbortController();
    controller.current = abort;
    setBusy(true);
    try {
      for (const { file, key } of files) {
        setStatus('Checking ' + file.name);
        const sum = await checksum(file, abort.signal);
        const { form } = await mutate<{ form: Form | null }>(
          '/uploads',
          {
            filename: file.name,
            ...(rid ? { resource_id: rid } : { set_id: sid }),
            byte_count: file.size,
            sha256: sum,
          },
          'POST',
          key,
          abort.signal
        );
        if (form)
          await transfer(form, file, abort.signal, (p) =>
            setStatus(file.name + ' · ' + p + '% uploaded')
          );
        setStatus('Verifying ' + file.name);
        const asset = await mutate<Asset>(
          '/uploads/' + key + '/complete',
          {},
          'POST',
          undefined,
          abort.signal
        );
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
            abort.signal
          );
        setFiles((rest) => rest.filter((item) => item.key !== key));
        onChange();
      }
      setStatus(rid ? 'Files attached.' : 'Files added to the inbox.');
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
        <fieldset disabled={busy} className={ui.fieldGrid}>
          {!rid && (
            <p>
              Upload files to your private inbox. You can attach them to a
              Resource later.
            </p>
          )}
          {!rid && options.sets.length > 1 && (
            <label className={ui.field}>
              Private inbox
              <select value={sid} onChange={(e) => setSid(e.target.value)}>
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
          <label className={ui.field}>
            Files
            <input
              type="file"
              multiple
              onChange={(e) =>
                setFiles(
                  Array.from(e.target.files ?? [], (file) => ({
                    file,
                    key: crypto.randomUUID(),
                  }))
                )
              }
            />
          </label>
          <button
            className={ui.primary}
            disabled={!files.length || (!rid && !sid)}
          >
            Upload files
          </button>
        </fieldset>
        {busy && (
          <button
            type="button"
            className={ui.secondary}
            onClick={() => controller.current?.abort()}
          >
            Cancel transfer
          </button>
        )}
        <p role="status">{status}</p>
      </form>
    </details>
  );
}
