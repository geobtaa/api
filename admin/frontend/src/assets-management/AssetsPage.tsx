import { useCallback, useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router';
import { appUrl, request, type Page } from '../api';
import { resourcePath } from '../urlIds';
import { ui } from '../ui/styles';
import { Uploads } from './Uploads';
import { Manifest } from './Manifest';
import { base, mutate, errorMessage, type Asset, type Options } from './api';

function externalFileUrl(value: string) {
  try {
    const url = new URL(value);
    if (url.protocol === 'https:' || url.protocol === 'http:') return url.href;
  } catch {
    // Imported locations can be incomplete. Keep their labels readable.
  }
  return undefined;
}

function originalFileUrl(asset: Asset) {
  return asset.original_url
    ? externalFileUrl(asset.original_url)
    : asset.asset_id
      ? appUrl(base + '/' + asset.asset_id + '/file')
      : undefined;
}

function AssetDetails({
  asset,
  options,
  refresh,
}: {
  asset: Asset;
  options: Options;
  refresh: () => void;
}) {
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [remove, setRemove] = useState(false);
  const file = originalFileUrl(asset);
  const canEdit =
    asset.asset_id !== null &&
    options.sets.some((s) => s.set_id === asset.set_id);
  async function save(data: FormData) {
    setBusy(true);
    setMessage('');
    try {
      await mutate(
        '/' + asset.asset_id,
        {
          title: data.get('title'),
          label: data.get('label') || null,
          resource_id: data.get('resource_id') || null,
          reference_type: data.get('type') || null,
          thumbnail: data.has('thumbnail'),
          revision: asset.revision,
          remove,
        },
        'PATCH'
      );
      setMessage('Saved.');
      refresh();
    } catch (e) {
      setMessage(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <details>
      <summary>Details and actions</summary>
      <dl>
        {asset.asset_id && (
          <>
            <dt>File key</dt>
            <dd>
              <code>{asset.asset_id}</code>
            </dd>
          </>
        )}
        {asset.legacy_id && (
          <>
            <dt>Legacy ID</dt>
            <dd>
              {asset.legacy_id} {asset.friendly_id}
            </dd>
          </>
        )}
        <dt>File</dt>
        <dd>
          <a href={file}>{asset.filename}</a> · {asset.media_type} ·{' '}
          {asset.byte_count?.toLocaleString() ?? 'Unknown size'} bytes
        </dd>
        {asset.original_url && (
          <>
            <dt>Original URL</dt>
            <dd>{asset.original_url}</dd>
          </>
        )}
        <dt>Integrity</dt>
        <dd>{asset.integrity}</dd>
        {Object.entries(asset.checksums).map(([key, val]) => (
          <div key={key}>
            <dt>{key.toUpperCase()}</dt>
            <dd className={ui.code}>{val}</dd>
          </div>
        ))}
        {Object.entries(asset.derivatives).map(([name, url]) => (
          <div key={name}>
            <dt>Derivative</dt>
            <dd>
              <a href={externalFileUrl(url)}>{name}</a>
            </dd>
          </div>
        ))}
        <dt>Position</dt>
        <dd>{asset.position}</dd>
      </dl>
      {asset.has_preview && (
        <img
          loading="lazy"
          src={appUrl(base + '/' + asset.asset_id + '/file?preview=true')}
          width="128"
          alt={'Preview of ' + asset.title}
        />
      )}
      {canEdit && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void save(new FormData(e.currentTarget));
          }}
        >
          <fieldset disabled={busy} className={ui.fieldGrid}>
            <label className={ui.field}>
              Title
              <input
                name="title"
                className={ui.input}
                required
                maxLength={500}
                defaultValue={asset.title}
              />
            </label>
            <label className={ui.field}>
              Display label
              <input
                name="label"
                className={ui.input}
                maxLength={255}
                defaultValue={asset.label ?? ''}
              />
            </label>
            <label className={ui.field}>
              Resource ID
              <input
                name="resource_id"
                className={ui.input}
                defaultValue={asset.resource_id ?? ''}
              />
              <small>Leave empty to keep this file in the Set inbox.</small>
            </label>
            <label className={ui.field}>
              Reference type
              <select name="type" defaultValue={asset.reference_type ?? ''}>
                <option value="">Unspecified</option>
                {asset.reference_type &&
                  !options.types.includes(asset.reference_type) && (
                    <option>{asset.reference_type}</option>
                  )}

                {options.types.map((t) => (
                  <option key={t}>{t}</option>
                ))}
              </select>
            </label>
            <label>
              <input
                name="thumbnail"
                type="checkbox"
                defaultChecked={asset.thumbnail}
              />{' '}
              Use as thumbnail
            </label>
            <label>
              <input
                type="checkbox"
                checked={remove}
                onChange={(e) => setRemove(e.target.checked)}
              />{' '}
              Remove asset
            </label>
            <button className={ui.primary}>
              {remove ? 'Confirm removal' : 'Save asset'}
            </button>
          </fieldset>
        </form>
      )}
      <p role="status">{message}</p>
    </details>
  );
}

export function ResourceAssets({
  rid,
  setId,
}: {
  rid: string;
  setId: string | null;
}) {
  const [open, setOpen] = useState(false);
  const [page, setPage] = useState<Page<Asset>>();
  const [error, setError] = useState('');
  const query = new URLSearchParams({
    resource_id: rid,
    ...(setId ? { set_id: setId } : {}),
  });
  useEffect(() => {
    if (!open) return;
    let active = true;
    request<Page<Asset>>(
      base + '?' + new URLSearchParams({ resource_id: rid, limit: '5' })
    )
      .then((result) => {
        if (active) setPage(result);
      })
      .catch((e) => {
        if (active) setError(errorMessage(e));
      });
    return () => {
      active = false;
    };
  }, [rid, open]);
  return (
    <section aria-label="Resource assets" className={ui.notice}>
      <h2>Assets</h2>
      <details
        onToggle={(e) => {
          setOpen(e.currentTarget.open);
          if (!e.currentTarget.open) {
            setError('');
            setPage(undefined);
          }
        }}
      >
        <summary>Attached files</summary>
        {open &&
          (error ? (
            <p role="alert">{error}</p>
          ) : page ? (
            <>
              <p role="status">
                {page.total} attached {page.total === 1 ? 'file' : 'files'}
              </p>
              <ol>
                {page.items.map((a) => (
                  <li key={a.asset_id ?? 'bridge-' + a.bridge_row_id}>
                    <a href={originalFileUrl(a)}>{a.label || a.filename}</a>
                    {a.thumbnail ? ' · Thumbnail' : ''}
                  </li>
                ))}
              </ol>
            </>
          ) : (
            <p role="status">Loading files…</p>
          ))}
      </details>
      <Link to={'/assets?' + query}>View and manage Resource assets</Link>
    </section>
  );
}

export function AssetsPage() {
  const [params, setParams] = useSearchParams();
  const rid = params.get('resource_id') ?? undefined;
  const sid = params.get('set_id') ?? undefined;
  const [page, setPage] = useState<Page<Asset> | null>(null);
  const [options, setOptions] = useState<Options>();
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const offset = Math.max(0, Number(params.get('offset')) || 0);
  const q = params.get('q') ?? '';
  const inbox = params.get('inbox') === 'true';
  useEffect(() => {
    let active = true;
    const filters = new URLSearchParams({
      q,
      inbox: String(inbox),
      offset: String(offset),
      ...(rid ? { resource_id: rid } : {}),
    });
    Promise.all([
      request<Page<Asset>>(base + '?' + filters),
      request<Options>(base + '/options'),
    ])
      .then(([result, opts]) => {
        if (active) {
          setPage(result);
          setOptions(opts);
          setError('');
        }
      })
      .catch((e) => {
        if (active) setError(errorMessage(e));
      });
    return () => {
      active = false;
    };
  }, [q, inbox, offset, rid, revision]);
  const refresh = useCallback(() => setRevision((r) => r + 1), []);
  function change(k: string, v: string) {
    setParams((p) => {
      if (k !== 'offset') p.delete('offset');
      if (v) p.set(k, v);
      else p.delete(k);
      return p;
    });
  }
  return (
    <main id="main-content" className={ui.page}>
      {rid && <Link to={resourcePath(rid)}>← Resource {rid}</Link>}
      <h1>Assets</h1>
      {options?.sets.length &&
      (!rid || options.sets.some((s) => s.set_id === sid)) ? (
        <Uploads
          key={rid ?? 'inbox'}
          rid={rid}
          setId={sid}
          options={options}
          onChange={refresh}
        />
      ) : null}
      {options && (options.manifest || params.has('batch')) && !rid && (
        <Manifest
          onComplete={refresh}
          enabled={options.manifest}
          canDownload={options.download_results}
        />
      )}
      <form
        className={ui.search}
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          change(
            'q',
            String(new FormData(e.currentTarget).get('q') ?? '').trim()
          );
        }}
      >
        <label>
          Search assets
          <input
            className={ui.input}
            name="q"
            key={q}
            defaultValue={q}
            placeholder="Filename, title, ID or creation date"
          />
        </label>
        <button className={ui.secondary}>Search</button>
      </form>
      {!rid && (
        <label className={ui.checkbox}>
          <input
            type="checkbox"
            checked={inbox}
            onChange={(e) => change('inbox', e.target.checked ? 'true' : '')}
          />{' '}
          Unassigned files only
        </label>
      )}
      {error ? (
        <div role="alert">
          {error}{' '}
          <button className={ui.secondary} onClick={refresh}>
            Retry
          </button>
        </div>
      ) : page ? (
        <>
          <p role="status">
            {page.total} {page.total === 1 ? 'asset' : 'assets'}
          </p>
          <div className={ui.tableRegion}>
            <table className={ui.table}>
              <thead>
                <tr>
                  {[
                    'Title',
                    'Resource',
                    'Display label',
                    'Reference type',
                    'Thumbnail',
                    'Asset details',
                  ].map((h) => (
                    <th key={h}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {page.items.map((a) => (
                  <tr key={a.asset_id ?? 'bridge-' + a.bridge_row_id}>
                    <th>{a.title}</th>
                    <td>
                      {a.resource_id ? (
                        <Link to={resourcePath(a.resource_id)}>
                          {a.resource_id}
                        </Link>
                      ) : (
                        'Inbox · ' + a.set_id
                      )}
                    </td>
                    <td>{a.label}</td>
                    <td>{a.reference_type}</td>
                    <td>{a.thumbnail ? 'Yes' : 'No'}</td>
                    <td>
                      {options && (
                        <AssetDetails
                          key={a.revision}
                          asset={a}
                          options={options}
                          refresh={refresh}
                        />
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <nav aria-label="Asset pages" className={ui.pagination}>
            <button
              disabled={!offset}
              className={ui.secondary}
              onClick={() =>
                change('offset', String(Math.max(0, offset - page.limit)))
              }
            >
              Previous
            </button>
            <button
              disabled={offset + page.limit >= page.total}
              className={ui.secondary}
              onClick={() => change('offset', String(offset + page.limit))}
            >
              Next
            </button>
          </nav>
        </>
      ) : (
        <p role="status">Loading assets…</p>
      )}
    </main>
  );
}
