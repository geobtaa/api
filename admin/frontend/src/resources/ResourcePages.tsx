import { CatalogDeletion } from '../ui/CatalogDeletion';
import { ApiError, appUrl } from '../api';
import { ResourceAssets } from '../assets-management/AssetsPage';
import { showWorkManagement } from '../config/features';
import { resourcePath, resourceApiPath, decodeId } from '../urlIds';
import { ui } from '../ui/styles';
import { TextInput, ActionButton } from '../ui/controls';
import { useEffect, useState } from 'react';
import { SaveSelection, type SavedSelection } from './ResourceSelections';
import { ValidateSelection } from '../jobs/Jobs';
import { PublicationBadge } from './ResourcePublication';
import type { PublicationState } from './publication';
import { ResourceThumbnail } from './ResourceThumbnail';
import { ResourceFacets } from './ResourceFacets';
import { ResourcePreview } from './ResourcePreview';
import { ResourceEditor, type ResourceDetailData } from './ResourceEditor';
import { Link, useParams, useSearchParams } from 'react-router';
import { request, type SetRecord } from '../sets/api';

export type Resource = {
  set_deleted?: boolean;
  source_id: string | null;
  can_delete?: boolean;
  can_associate?: boolean;
  id: string;
  set_id: string | null;
  set_title: string | null;
  publication_state: string;
  can_restore?: boolean;
  publication_targets?: PublicationState[];
  publication_blocker?: string | null;
  lock_version: number;
  metadata: Record<string, unknown>;
};
type Page = {
  can_create?: boolean;
  can_bulk_edit?: boolean;
  can_validate?: boolean;
  can_delete?: boolean;
  can_select?: boolean;
  can_publish?: boolean;
  can_associate?: boolean;
  items: Resource[];
  total: number;
  offset: number;
  limit: number;
};
export const resourceBase = '/api/v1/admin/resources';
export function ResourceList() {
  const [params, setParams] = useSearchParams();
  const q = params.get('q') ?? '';
  const setId = params.get('set_id') ?? '';
  const filters = params.get('filters') ?? '';
  const [revision, setRevision] = useState(0);
  const [permissions, setPermissions] = useState<
    Pick<Page, 'can_create' | 'can_bulk_edit'>
  >({});
  const [message, setMessage] = useState('');
  const [showFilters, setShowFilters] = useState(false);
  const scope: Record<string, string> = {
    ...(setId ? { set_id: setId } : {}),
    ...(filters ? { filters } : {}),
  };
  const offset = Math.max(0, Number(params.get('offset')) || 0);
  return (
    <main id="main-content" className={ui.page}>
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <h1 className="m-0">Resources</h1>
        <div className="contents sm:flex sm:flex-wrap sm:items-center sm:gap-2">
          {permissions.can_bulk_edit && (
            <Link
              className={ui.textAction + ' gap-1.5 max-sm:order-1'}
              to="/resource-bulk-actions"
            >
              <svg
                width="16"
                height="16"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d="M3 4v6h6M3 10a9 9 0 1 1 2 8M12 7v5l3 2" />
              </svg>
              Bulk edit history
            </Link>
          )}
          <ActionButton
            className={`${ui.secondary} order-1 sm:order-none md:hidden`}
            aria-expanded={showFilters}
            aria-controls="resource-sidebar"
            onClick={() => setShowFilters(!showFilters)}
          >
            {showFilters ? 'Hide filters' : 'Show filters'}
          </ActionButton>
          <div className="flex flex-wrap items-center gap-2 max-sm:order-2">
            {' '}
            <Link
              className={ui.secondary}
              to={`/resources/csv${setId ? `?set_id=${encodeURIComponent(setId)}` : ''}`}
            >
              Import CSV
            </Link>
            <a
              className={ui.secondary}
              href={appUrl(
                `${resourceBase}/csv/export?${new URLSearchParams({ ...scope, q, format: 'technical' })}`
              )}
            >
              Export filtered CSV
            </a>
            <a
              className={ui.textAction}
              href={appUrl(
                resourceBase +
                  '/csv/export?' +
                  new URLSearchParams({ ...scope, q, format: 'geomg' })
              )}
            >
              Export legacy CSV
            </a>
          </div>
          {permissions.can_create && (
            <Link
              className={ui.primary}
              to={`/resources/new${setId ? `?set_id=${encodeURIComponent(setId)}` : ''}`}
            >
              <span aria-hidden="true">+</span> New Resource
            </Link>
          )}
        </div>
      </div>
      {setId && (
        <SetScope
          key={setId}
          id={setId}
          clear={() =>
            setParams({ ...(q ? { q } : {}), ...(filters ? { filters } : {}) })
          }
        />
      )}
      <div className="grid grid-cols-1 items-start gap-5 md:grid-cols-[18rem_minmax(0,1fr)] lg:gap-7">
        <aside
          id="resource-sidebar"
          className={`min-w-0 rounded-lg border border-border bg-surface shadow-xs md:block ${showFilters ? 'block' : 'hidden'}`}
          aria-label="Filter Resources"
        >
          <ResourceFacets
            revision={revision}
            {...{ q, setId, filters }}
            change={(value) =>
              setParams({
                q,
                ...(setId ? { set_id: setId } : {}),
                ...(value ? { filters: value } : {}),
              })
            }
          />
        </aside>
        <section className="min-w-0" aria-label="Resource results">
          <form
            className="mb-3"
            role="search"
            onSubmit={(event) => {
              event.preventDefault();
              setParams({
                ...scope,
                q: String(
                  new FormData(event.currentTarget).get('q') ?? ''
                ).trim(),
              });
            }}
          >
            <label className="sr-only" htmlFor="resource-search">
              Search title or Resource ID
            </label>
            <div className="flex w-full items-center gap-2">
              <TextInput
                className="h-10 min-w-0 flex-1"
                placeholder="Search title or Resource ID"
                id="resource-search"
                name="q"
                type="search"
                defaultValue={q}
                key={q}
                maxLength={200}
              />
              <ActionButton className={ui.secondary}>Search</ActionButton>
            </div>
          </form>
          {message && (
            <div className="mb-3 flex items-center justify-between gap-2 rounded-md bg-success-soft px-3 py-1 text-sm text-success">
              <span role="status">{message}</span>
              <ActionButton
                className={ui.textAction}
                aria-label="Dismiss message"
                onClick={() => setMessage('')}
              >
                ×
              </ActionButton>
            </div>
          )}
          <ResourceResults
            key={`${setId}:${q}:${offset}:${filters}`}
            revision={revision}
            onLoaded={setPermissions}
            onPublished={(text) => {
              setMessage(text);
              setRevision((v) => v + 1);
            }}
            q={q}
            filters={filters}
            setId={setId}
            offset={offset}
            changePage={(next) =>
              setParams({ ...scope, q, offset: String(next) })
            }
          />
        </section>
      </div>
    </main>
  );
}
function SetScope({ id, clear }: { id: string; clear: () => void }) {
  const [title, setTitle] = useState(id);
  useEffect(() => {
    let active = true;
    request<SetRecord>(`/api/v1/admin/sets/${encodeURIComponent(id)}`)
      .then((item) => {
        if (active) setTitle(item.title);
      })
      .catch(() => {
        /* Keep the explicit scope visible even without Set read access. */
      });
    return () => {
      active = false;
    };
  }, [id]);
  return (
    <div className={`${ui.notice} ${ui.toolbar}`} aria-label="Set filter">
      <p>
        Set: <Link to={`/sets/${encodeURIComponent(id)}`}>{title}</Link>
      </p>
      <ActionButton type="button" className={ui.secondary} onClick={clear}>
        Clear Set filter
      </ActionButton>
    </div>
  );
}
function ResourceResults({
  q,
  filters,
  setId,
  offset,
  changePage,
  onLoaded,
  onPublished,
  revision,
}: {
  revision: number;
  q: string;
  filters: string;
  setId: string;
  offset: number;
  changePage: (value: number) => void;
  onLoaded: (permissions: Pick<Page, 'can_create' | 'can_bulk_edit'>) => void;
  onPublished: (text: string) => void;
}) {
  const [selected, setSelected] = useState<string[]>([]);
  const [allMatches, setAllMatches] = useState<SavedSelection | null>(null);
  function selectRows(ids: string[]) {
    setAllMatches(null);
    setSelected(ids);
  }
  const [page, setPage] = useState<Page | null>(null);
  const [error, setError] = useState(false);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let active = true;
    request<Page>(
      `${resourceBase}?${new URLSearchParams({ q, ...(filters ? { filters } : {}), offset: String(offset), ...(setId ? { set_id: setId } : {}) })}`
    )
      .then((result) => {
        if (!active) return;
        setPage(result);
        onLoaded({
          can_create: result.can_create,
          can_bulk_edit: result.can_bulk_edit,
        });
        setSelected((ids) =>
          ids.filter((id) => result.items.some((row) => row.id === id))
        );
      })
      .catch(() => {
        if (active) setError(true);
      });
    return () => {
      active = false;
    };
  }, [q, setId, offset, retry, filters, revision, onLoaded]);
  if (error)
    return (
      <div role="alert" className={ui.notice}>
        <p>Resources could not be loaded. Check your access and connection.</p>
        <ActionButton
          className={ui.secondary}
          onClick={() => {
            setError(false);
            setRetry(retry + 1);
          }}
        >
          Retry
        </ActionButton>
      </div>
    );
  if (!page) return <p role="status">Loading Resources…</p>;
  const browseParams = new URLSearchParams();
  if (setId) browseParams.set('set_id', setId);
  if (q) browseParams.set('q', q);
  if (filters) browseParams.set('filters', filters);
  if (offset) browseParams.set('offset', String(offset));
  const count = allMatches?.total ?? selected.length;
  const paged = offset > 0 || page.total > page.limit;
  return (
    <>
      <div
        className={`sticky top-0 z-20 flex min-h-14 flex-wrap items-center gap-x-2 gap-y-1 rounded-t-lg border border-border px-3 py-2 text-sm sm:gap-x-3 sm:px-4 lg:top-[var(--header-height,4.5rem)] ${count ? 'bg-active-soft' : 'bg-surface-subtle'}`}
      >
        {page.items.length > 0 && (
          <>
            <SaveSelection
              key={JSON.stringify([
                revision,
                selected,
                allMatches?.selection_id,
              ])}
              allMatches={allMatches}
              selectAll={(selection) => {
                setSelected([]);
                setAllMatches(selection);
              }}
              single={
                page.can_select && selected.length === 1
                  ? page.items.find((item) => item.id === selected[0])
                  : undefined
              }
              canPublishGroup={page.can_select && page.can_publish}
              canAssociate={page.can_select && page.can_associate}
              canSelect={!!page.can_select}
              paged={paged}
              onPublished={(message) => {
                selectRows([]);
                onPublished(message);
              }}
              onDelete={
                page.can_delete
                  ? () => {
                      selectRows([]);
                      setPage(null);
                      if (offset) changePage(0);
                      else setRetry(retry + 1);
                    }
                  : undefined
              }
              q={q}
              setId={setId}
              filters={filters}
              total={page.total}
              bulk={page.can_select && page.can_bulk_edit}
              selected={selected}
            />
            <label className="flex min-h-9 cursor-pointer items-center gap-3 font-medium">
              <TextInput
                ref={(node) => {
                  if (node)
                    node.indeterminate =
                      count > 0 && !allMatches && count < page.items.length;
                }}
                aria-label={
                  allMatches
                    ? 'Clear selection across pages'
                    : 'Select all Resources on this page'
                }
                type="checkbox"
                checked={!!allMatches || selected.length === page.items.length}
                onChange={(event) =>
                  selectRows(
                    event.target.checked
                      ? page.items.map((item) => item.id)
                      : []
                  )
                }
              />
              <span role="status">
                {allMatches
                  ? `All ${count.toLocaleString()} selected`
                  : count
                    ? `${count.toLocaleString()} selected`
                    : paged
                      ? 'Select page'
                      : 'Select all'}
              </span>
            </label>
          </>
        )}
        <div
          className={count && !paged ? 'ml-auto hidden sm:block' : 'ml-auto'}
        >
          {paged ? (
            <ResourcePagination
              page={page}
              offset={offset}
              changePage={changePage}
              position="top"
            />
          ) : (
            <span className="text-text-secondary tabular-nums">
              {page.total.toLocaleString()}{' '}
              {page.total === 1 ? 'Resource' : 'Resources'}
            </span>
          )}
        </div>
      </div>
      {showWorkManagement && page.can_validate && selected.length > 0 && (
        <ValidateSelection
          key={selected.join('\u0000')}
          selection={page.items.filter((item) => selected.includes(item.id))}
        />
      )}
      {page.items.length === 0 ? (
        <p>No Resources match. Try changing your search or filters.</p>
      ) : (
        <section
          className="overflow-hidden rounded-b-lg border border-t-0 border-border bg-surface shadow-xs"
          aria-label="Resources"
        >
          <ol className="m-0 list-none divide-y divide-border p-0">
            {page.items.map((item, index) => {
              const metadata = item.metadata;
              const values = (value: unknown): string =>
                Array.isArray(value)
                  ? value
                      .filter(
                        (part) =>
                          typeof part === 'string' || typeof part === 'number'
                      )
                      .join(' · ')
                  : typeof value === 'string' || typeof value === 'number'
                    ? String(value)
                    : '';
              const description = values(metadata.dct_description_sm);
              const context = [
                values(metadata.schema_provider_s),
                values(metadata.gbl_resourceClass_sm),
                values(metadata.dct_issued_s) ||
                  values(metadata.gbl_indexYear_im),
              ].filter(Boolean);
              return (
                <li
                  key={item.id}
                  className={`flex items-start gap-3 px-3 py-3 transition-colors sm:px-4 sm:py-2 hover:bg-surface-subtle ${allMatches || selected.includes(item.id) ? 'bg-active-soft' : ''}`}
                >
                  <TextInput
                    className="mt-1 shrink-0"
                    aria-label={`Select ${item.id}`}
                    type="checkbox"
                    checked={!!allMatches || selected.includes(item.id)}
                    disabled={!!allMatches}
                    onChange={(event) =>
                      selectRows(
                        event.target.checked
                          ? [...selected, item.id]
                          : selected.filter((id) => id !== item.id)
                      )
                    }
                  />
                  <div className="hidden sm:block">
                    <ResourceThumbnail key={item.id} id={item.id} />
                  </div>
                  <div className="flex min-w-0 flex-1 flex-col gap-0.5 sm:min-h-24">
                    <div className="flex items-baseline gap-2">
                      <span className="hidden shrink-0 text-xs text-text-muted tabular-nums sm:inline">
                        {(offset + index + 1).toLocaleString()}.
                      </span>
                      <Link
                        className="min-w-0 text-base font-semibold leading-snug text-active [overflow-wrap:anywhere] hover:underline sm:truncate"
                        title={String(metadata.dct_title_s || 'Untitled')}
                        to={`${resourcePath(item.id)}${browseParams.size ? `?${browseParams}` : ''}`}
                      >
                        {String(metadata.dct_title_s || 'Untitled')}
                      </Link>
                      <PublicationBadge
                        state={item.publication_state}
                        blocker={item.publication_blocker}
                      />
                    </div>
                    {context.length > 0 && (
                      <p
                        className="m-0 truncate text-xs leading-4 text-text-secondary"
                        title={context.join(' · ')}
                      >
                        {context.join(' · ')}
                      </p>
                    )}
                    {description && (
                      <p className="m-0 line-clamp-2 text-sm leading-[18px] text-text-secondary">
                        {description}
                      </p>
                    )}
                    <div className="mt-auto flex min-w-0 items-center gap-3 text-xs leading-4 text-text-muted">
                      <span
                        className="min-w-0 truncate font-mono"
                        title={item.id}
                      >
                        {item.id}
                      </span>
                      {item.set_deleted ? (
                        <span>{item.set_title} (deleted)</span>
                      ) : (
                        item.set_id && (
                          <Link
                            className="min-w-0 truncate text-primary hover:underline"
                            title={item.set_title ?? undefined}
                            to={`/sets/${item.set_id}`}
                          >
                            {item.set_title}
                          </Link>
                        )
                      )}
                    </div>
                  </div>
                </li>
              );
            })}
          </ol>
        </section>
      )}
      {paged && (
        <div className="mt-3 flex justify-end">
          <ResourcePagination
            page={page}
            offset={offset}
            changePage={changePage}
            position="bottom"
          />
        </div>
      )}
    </>
  );
}
function ResourcePagination({
  page,
  offset,
  changePage,
  position,
}: {
  page: Page;
  offset: number;
  changePage: (offset: number) => void;
  position: 'top' | 'bottom';
}) {
  return (
    <nav
      aria-label={`Resource pagination ${position}`}
      className="flex items-center gap-2 text-sm"
    >
      <span className="whitespace-nowrap text-text-secondary tabular-nums">
        {page.total ? (offset + 1).toLocaleString() : 0}–
        {Math.min(offset + page.items.length, page.total).toLocaleString()} of{' '}
        {page.total.toLocaleString()}
      </span>
      <ActionButton
        className={
          ui.textAction +
          ' justify-center border border-border bg-surface size-8'
        }
        disabled={offset === 0}
        onClick={() => changePage(Math.max(0, offset - page.limit))}
      >
        <span className="sr-only">Previous</span>
        <span aria-hidden="true" className="text-xl">
          ‹
        </span>
      </ActionButton>
      <ActionButton
        className={
          ui.textAction +
          ' justify-center border border-border bg-surface size-8'
        }
        disabled={offset + page.limit >= page.total}
        onClick={() => changePage(offset + page.limit)}
      >
        <span className="sr-only">Next</span>
        <span aria-hidden="true" className="text-xl">
          ›
        </span>
      </ActionButton>
    </nav>
  );
}
export function ResourceDetail() {
  const [params] = useSearchParams();
  const { resourceId } = useParams();
  const id = decodeId(resourceId ?? '');
  const backParams = new URLSearchParams();
  for (const field of ['set_id', 'q', 'offset', 'filters']) {
    const value = params.get(field);
    if (value) backParams.set(field, value);
  }
  const returnTo = `/resources${backParams.size ? `?${backParams}` : ''}`;
  return (
    <main id="main-content" className={ui.page}>
      <Link className={ui.backLink} to={returnTo}>
        ← Resources
      </Link>
      <ResourceRecord key={id} id={id} />
    </main>
  );
}
function geoportalResourceUrl(id: string) {
  // A mounted GEOMG shares the Geoportal's origin. A standalone copy owns /resources.
  const base =
    import.meta.env.VITE_GEOPORTAL_BASE_URL ||
    (import.meta.env.BASE_URL === '/' ? 'https://geo.btaa.org' : '');
  return `${base.replace(/\/+$/, '')}/resources/${encodeURIComponent(id)}`;
}

function ResourceRecord({ id }: { id: string }) {
  const [item, setItem] = useState<ResourceDetailData | null>(null);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    request<ResourceDetailData>(resourceApiPath(id))
      .then((value) => {
        if (active) setItem(value);
      })
      .catch((err) => {
        if (active)
          setError(err instanceof ApiError ? err.code : 'unavailable');
      });
    return () => {
      active = false;
    };
  }, [id, attempt]);
  if (error === 'not_found' || error === 'forbidden')
    return <p role="alert">Resource unavailable or outside your access.</p>;
  if (error)
    return (
      <div role="alert" className={ui.notice}>
        {error === 'unauthenticated'
          ? 'Sign in to continue.'
          : 'Could not load this Resource.'}{' '}
        <ActionButton
          className={ui.secondary}
          onClick={() => {
            setError('');
            setAttempt((n) => n + 1);
          }}
        >
          Retry
        </ActionButton>
      </div>
    );
  if (!item) return <p role="status">Loading Resource…</p>;
  return (
    <>
      <header className="mb-4 flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <div className="min-w-0 flex-1 basis-80">
          <h1 className="mb-2 [overflow-wrap:anywhere]">
            {String(item.metadata.dct_title_s || 'Untitled')}
          </h1>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <span className={`${ui.code} !m-0`}>{item.id}</span>
            <a
              className="inline-flex items-center gap-1 text-sm font-medium text-active hover:text-active-hover hover:underline"
              href={geoportalResourceUrl(item.id)}
              target="_blank"
              rel="noopener noreferrer"
            >
              View in Geoportal
              <span aria-hidden="true">↗</span>
              <span className="sr-only"> (opens in a new tab)</span>
            </a>
          </div>
        </div>
        <div className="ml-auto flex flex-wrap items-center justify-end gap-3 text-sm">
          {item.set_deleted ? (
            <span>{item.set_title} (deleted)</span>
          ) : (
            item.set_id && (
              <Link
                className="text-active hover:underline"
                to={`/sets/${item.set_id}`}
              >
                {item.set_title}
              </Link>
            )
          )}
          {item.can_delete && (
            <CatalogDeletion
              kind="resources"
              ids={[item.id]}
              title={String(item.metadata.dct_title_s || item.id)}
            />
          )}
        </div>
      </header>
      <div className="my-4 grid items-start gap-5 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <div className="min-w-0 [&>section]:my-0">
          <ResourceEditor item={item} onSaved={setItem} />
        </div>
        <aside
          className="min-w-0 lg:sticky lg:top-24"
          aria-label="Resource preview panel"
        >
          <ResourcePreview id={item.id} version={item.lock_version} />
        </aside>
      </div>
      <ResourceAssets key={id} rid={id} />
      <details className={ui.notice}>
        <summary>Saved metadata JSON</summary>
        <pre className="max-w-xl whitespace-pre-wrap text-xs [overflow-wrap:anywhere]">
          {JSON.stringify(item.metadata, null, 2)}
        </pre>
      </details>
      {item.source_record && (
        <details className={ui.notice}>
          <summary>Import evidence and warnings</summary>
          <ul>
            {item.import_warnings.map((warning, index) => (
              <li key={index}>{warning}</li>
            ))}
          </ul>
          <pre className="max-w-xl whitespace-pre-wrap text-xs [overflow-wrap:anywhere]">
            {JSON.stringify(item.source_record, null, 2)}
          </pre>
        </details>
      )}
    </>
  );
}
