import { useCallback, useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router';
import { request, type Page } from '../api';
import { resourcePath } from '../urlIds';
import { ui } from '../ui/styles';
import { AssetDetails } from './AssetDetails';
import { AssetPreview } from './AssetPreview';
import {
  fileFormat,
  fileSize,
  originalFileUrl,
  externalFileUrl,
} from './files';
import './assets.css';
import { Uploads } from './Uploads';
import { Manifest } from './Manifest';
import { base, errorMessage, type Asset, type Options } from './api';

export function ResourceAssets({
  rid,
  setId,
}: {
  rid: string;
  setId: string | null;
}) {
  const [page, setPage] = useState<Page<Asset>>();
  const [error, setError] = useState('');
  const query = new URLSearchParams({
    resource_id: rid,
    ...(setId ? { set_id: setId } : {}),
  });
  useEffect(() => {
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
  }, [rid]);
  return (
    <section aria-label="Resource assets" className={ui.notice}>
      <h2>Assets</h2>
      {error ? (
        <p role="alert">{error}</p>
      ) : page ? (
        <>
          <p role="status">
            {page.total} attached {page.total === 1 ? 'file' : 'files'}
          </p>
          <ol className="asset-attached-list">
            {page.items.map((a) => (
              <li key={a.asset_id ?? 'bridge-' + a.bridge_row_id}>
                <AssetPreview asset={a} />
                <a href={originalFileUrl(a)}>{a.label || a.filename}</a>
                {a.thumbnail ? ' · Thumbnail' : ''}
              </li>
            ))}
          </ol>
        </>
      ) : (
        <p role="status">Loading files…</p>
      )}
      <Link to={'/assets?' + query}>View and manage Resource assets</Link>
    </section>
  );
}

export function AssetsPage() {
  const [params, setParams] = useSearchParams();
  const rid = params.get('resource_id') ?? undefined;
  const sid = params.get('set_id') ?? undefined;
  const [result, setResult] = useState<{
    filters: string;
    page?: Page<Asset>;
    error?: string;
  }>();
  const [options, setOptions] = useState<Options>();
  const gallery = params.get('view') !== 'list';
  const [revision, setRevision] = useState(0);
  const offset = Math.max(0, Number(params.get('offset')) || 0);
  const q = params.get('q') ?? '';
  const inbox = params.get('inbox') === 'true';
  const filters = new URLSearchParams({
    q,
    inbox: String(inbox),
    offset: String(offset),
    ...(rid ? { resource_id: rid } : {}),
  }).toString();
  const page = result?.filters === filters ? result.page : undefined;
  const error = result?.filters === filters ? result.error : undefined;
  useEffect(() => {
    let active = true;
    Promise.all([
      request<Page<Asset>>(base + '?' + filters),
      request<Options>(base + '/options'),
    ])
      .then(([result, opts]) => {
        if (active) {
          setResult({ filters, page: result });
          setOptions(opts);
        }
      })
      .catch((e) => {
        if (active) setResult({ filters, error: errorMessage(e) });
      });
    return () => {
      active = false;
    };
  }, [filters, revision]);
  const refresh = useCallback(() => setRevision((r) => r + 1), []);
  function change(k: string, v: string) {
    setParams((p) => {
      if (k !== 'offset' && k !== 'view') p.delete('offset');
      if (v) p.set(k, v);
      else p.delete(k);
      return p;
    });
  }
  return (
    <main id="main-content" className="asset-library">
      {rid && <Link to={resourcePath(rid)}>← Resource {rid}</Link>}
      <header className="asset-heading">
        <h1>Assets</h1>
      </header>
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
      <div className="asset-tools">
        {!rid && (
          <div
            className="asset-scopes"
            role="group"
            aria-label="Inventory scope"
          >
            <button aria-pressed={!inbox} onClick={() => change('inbox', '')}>
              All assets
            </button>
            <button
              aria-pressed={inbox}
              onClick={() => change('inbox', 'true')}
            >
              Inbox
            </button>
          </div>
        )}
        <form
          className="asset-search"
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
            <span className="sr-only">Search assets</span>
            <input
              className={ui.input}
              name="q"
              key={q}
              defaultValue={q}
              placeholder="Search by filename, title, ID or date"
            />
          </label>
          <button className={ui.secondary}>Search</button>
        </form>
      </div>
      {error ? (
        <div role="alert">
          {error}{' '}
          <button className={ui.secondary} onClick={refresh}>
            Retry
          </button>
        </div>
      ) : page ? (
        <>
          <div className="asset-display-bar">
            <p role="status">
              <strong>
                {page.total.toLocaleString()}{' '}
                {page.total === 1 ? 'asset' : 'assets'}
              </strong>
              {page.items.length > 0 && (
                <span>
                  Showing {(page.offset + 1).toLocaleString()}–
                  {(page.offset + page.items.length).toLocaleString()}
                </span>
              )}
            </p>
            <div
              className="asset-views"
              role="group"
              aria-label="Inventory layout"
            >
              <button
                aria-pressed={!gallery}
                onClick={() => change('view', 'list')}
              >
                <i className="asset-list-icon" aria-hidden="true" />
                List
              </button>
              <button aria-pressed={gallery} onClick={() => change('view', '')}>
                <i className="asset-grid-icon" aria-hidden="true" />
                Gallery
              </button>
            </div>
          </div>
          {page.items.length ? (
            <ul className={'asset-results ' + (gallery ? 'gallery' : 'list')}>
              {page.items.map((a) => (
                <li
                  key={a.asset_id ?? 'bridge-' + a.bridge_row_id}
                  className="asset-item"
                >
                  <AssetPreview asset={a} />
                  <div className="asset-identity">
                    <h2>{a.title || a.filename}</h2>
                    {a.title &&
                      a.title !== a.filename &&
                      !/^[0-9a-f-]{32,}(?:\.|$)/i.test(a.filename) && (
                        <p className="asset-filename">{a.filename}</p>
                      )}
                    <p className="asset-meta">
                      <span>{fileFormat(a)}</span>
                      <span>{fileSize(a.byte_count)}</span>
                      {a.thumbnail && (
                        <span className="asset-thumbnail-tag">Thumbnail</span>
                      )}
                    </p>
                    {a.label &&
                      a.label !== a.title &&
                      a.label !== a.filename && (
                        <p className="asset-label">{a.label}</p>
                      )}
                  </div>
                  <div className="asset-parent">
                    <span className="asset-caption">
                      {a.resource_id ? 'Resource' : 'Inbox'}
                    </span>
                    {a.resource_id ? (
                      <Link to={resourcePath(a.resource_id)}>
                        {a.resource_title || a.resource_id}
                      </Link>
                    ) : (
                      <span>{a.set_id}</span>
                    )}
                  </div>
                  <div className="asset-links">
                    {originalFileUrl(a) ? (
                      <a
                        className="asset-open"
                        href={originalFileUrl(a)}
                        aria-label={'Open original ' + a.filename}
                      >
                        Open original <span aria-hidden="true">↗</span>
                      </a>
                    ) : (
                      <span className="asset-caption">
                        Original unavailable
                      </span>
                    )}
                    {Object.entries(a.derivatives).map(([name, value]) => {
                      const url = externalFileUrl(value);
                      return url ? (
                        <a className="asset-derivative" key={name} href={url}>
                          {name}
                        </a>
                      ) : null;
                    })}
                    {options && (
                      <AssetDetails
                        asset={a}
                        options={options}
                        refresh={refresh}
                      />
                    )}
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <div className="asset-empty">
              <h2>
                {q
                  ? 'No matching assets'
                  : inbox
                    ? 'The inbox is empty'
                    : 'No assets here yet'}
              </h2>
              {q && (
                <button
                  className={ui.secondary}
                  onClick={() => change('q', '')}
                >
                  Clear search
                </button>
              )}
            </div>
          )}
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
