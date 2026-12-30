import { useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router';
import { appUrl, request } from '../api';
import { ui } from '../ui/styles';
import { mutate, errorMessage, base } from './api';

type Row = {
  row: number;
  file_key: string;
  resource_id: string;
  reference_type: string;
  display_label: string;
  errors?: string[];
  disposition?: string;
  error?: string;
};
type Preview = { preview_hash: string; valid: boolean; rows: Row[] };
const fields = [
  'file_key',
  'resource_id',
  'reference_type',
  'display_label',
] as const;
export function Manifest({
  enabled,
  canDownload,
  onComplete,
}: {
  enabled: boolean;
  canDownload: boolean;
  onComplete: () => void;
}) {
  const [params, setParams] = useSearchParams();
  const batch = params.get('batch');
  const panel = useRef<HTMLDetailsElement>(null);
  const rowsInput = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (batch && panel.current) panel.current.open = true;
  }, [batch]);
  const [csv, setCsv] = useState('');
  const [preview, setPreview] = useState<Preview>();
  const [report, setReport] = useState<Row[]>([]);
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);
  const [key, setKey] = useState('');
  useEffect(() => {
    if (!batch) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const refresh = async () => {
      try {
        const result = await request<{ rows: Row[] }>(
          base + '/manifests/' + batch
        );
        if (!active) return;
        setReport(result.rows);
        if (result.rows.some((r) => r.disposition === 'pending'))
          timer = setTimeout(refresh, 1500);
        else onComplete();
      } catch (e) {
        if (active) setStatus(errorMessage(e));
      }
    };
    void refresh();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [batch, onComplete]);
  function changeCsv(value: string) {
    setPreview(undefined);
    setReport([]);
    setCsv(value);
    setStatus('');
    setParams((p) => {
      p.delete('batch');
      return p;
    });
  }
  function retryUnsuccessfulRows() {
    changeCsv(
      [
        fields.join(','),
        ...report
          .filter((r) => r.disposition !== 'applied')
          .map((r) =>
            fields.map((k) => '"' + r[k].replaceAll('"', '""') + '"').join(',')
          ),
      ].join('\n')
    );
    rowsInput.current?.focus();
  }
  async function act(confirm: boolean) {
    setBusy(true);
    setStatus('');
    try {
      if (confirm && preview) {
        const result = await mutate<{ batch_id: string }>(
          '/manifests',
          { csv, preview_hash: preview.preview_hash },
          'POST',
          key
        );
        setParams((p) => {
          p.set('batch', result.batch_id);
          return p;
        });
        setStatus('Manifest queued.');
      } else {
        setPreview(await mutate<Preview>('/manifests/preview', { csv }));
        setKey(crypto.randomUUID());
      }
    } catch (e) {
      setStatus(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  const rows = batch ? report : (preview?.rows ?? []);
  return (
    <details ref={panel} className={ui.panel}>
      <summary>Batch upload by manifest</summary>
      {enabled && (
        <>
          <p>
            Upload the files to the inbox, then use their file keys in a CSV
            with the columns {fields.join(', ')}. The display_label column is
            optional.
          </p>
          <label className={ui.field}>
            Manifest CSV
            <input
              type="file"
              accept=".csv,text/csv"
              disabled={busy}
              onChange={async (e) => {
                const f = e.target.files?.[0];
                if (f) {
                  if (f.size > 1048576) {
                    setStatus('Choose a CSV under 1 MiB.');
                    return;
                  }
                  changeCsv(await f.text());
                }
              }}
            />
          </label>
          <label className={ui.field}>
            Manifest rows
            <textarea
              ref={rowsInput}
              className={ui.input}
              value={csv}
              disabled={busy}
              onChange={(e) => changeCsv(e.target.value)}
            />
          </label>
        </>
      )}
      <div className={ui.actions}>
        {enabled && (
          <button
            className={ui.secondary}
            disabled={busy || !csv || !!batch}
            onClick={() => void act(false)}
          >
            Preview manifest
          </button>
        )}
        {!batch && preview?.valid && (
          <button
            className={ui.primary}
            disabled={busy}
            onClick={() => void act(true)}
          >
            Confirm attachments
          </button>
        )}
        {batch && canDownload && (
          <a href={appUrl(base + '/manifests/' + batch + '?download=true')}>
            Download row results
          </a>
        )}
        {enabled &&
          batch &&
          report.length > 0 &&
          !report.some((r) => r.disposition === 'pending') &&
          report.some((r) => r.disposition !== 'applied') && (
            <button className={ui.secondary} onClick={retryUnsuccessfulRows}>
              Retry unsuccessful rows
            </button>
          )}
      </div>
      <p role="status">
        {status}{' '}
        {rows.length > 0 &&
          rows.length +
            (rows.length === 1 ? ' row. ' : ' rows. ') +
            (batch
              ? rows.filter((r) => r.disposition === 'applied').length +
                ' applied.'
              : rows.filter((r) => !r.errors?.length).length +
                ' ready, ' +
                rows.filter((r) => r.errors?.length).length +
                ' excluded.')}
      </p>
      {!!rows.length && (
        <div className={ui.tableRegion}>
          <table className={ui.table}>
            <thead>
              <tr>
                {['Row', 'File key', 'Resource', 'Type', 'Label', 'Result'].map(
                  (h) => (
                    <th key={h}>{h}</th>
                  )
                )}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.row}>
                  <th>{r.row}</th>
                  {fields.map((k) => (
                    <td key={k}>{r[k]}</td>
                  ))}
                  <td>
                    {r.errors?.join('; ') ||
                      r.error ||
                      r.disposition ||
                      'Ready'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </details>
  );
}
