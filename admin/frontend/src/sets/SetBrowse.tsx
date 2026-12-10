import { CatalogDeletion } from '../ui/CatalogDeletion';
import { appUrl } from '../api';
import { encodeId } from '../urlIds';
import { CompactActivity } from '../ui/CompactActivity';
import { ui } from '../ui/styles';
import {
  TextInput,
  SelectControl,
  ActionButton,
  DataTable,
} from '../ui/controls';
import { useState } from 'react';
import { Link, useSearchParams } from 'react-router';
import { Load, Pages } from '../sources/SourceBrowse';
import {
  activityDateLabels,
  setBase,
  type SetRecord,
  type SetContract,
  type Page,
} from './api';
const sortLabels = {
  title: 'Title',
  code: 'Code',
  status: 'Status',
  updated_at: 'Updated',
  ...activityDateLabels,
};

export function SetList() {
  const [params] = useSearchParams();
  return <SetResults key={params.toString()} />;
}
function SetResults() {
  const [selected, setSelected] = useState<string[]>([]);
  const [revision, setRevision] = useState(0);
  const [params, setParams] = useSearchParams();
  const q = params.get('q') ?? '';
  const source = params.get('source_id') ?? '';
  const status = params.get('status') ?? '';
  const offset = Math.max(0, Number(params.get('offset')) || 0);
  const query = new URLSearchParams(params);
  if (!status) query.delete('status');
  query.set('limit', '25');
  query.set('offset', String(offset));
  return (
    <main id="main-content" className={ui.page}>
      <h1>Sets</h1>
      <p className={ui.intro}>
        Source-owned groups with their own scope and acquisition context.
      </p>
      {source && (
        <p>
          Source: <Link to={`/sources/${encodeId(source)}`}>{source}</Link> ·{' '}
          <Link to="/sets">All Sets</Link>
        </p>
      )}
      <Load<SetContract> url={'/api/v1/admin/contracts/sets'}>
        {(contract) => (
          <>
            {contract.create && (
              <Link className={ui.primary} to={`/sets/new?${params}`}>
                Create Set
              </Link>
            )}
            {(contract.create || contract.update) && (
              <Link className={ui.secondary} to="/sets/csv/import">
                Import CSV
              </Link>
            )}
            <a
              className={ui.secondary}
              href={appUrl('/api/v1/admin/sets/csv/export')}
            >
              Export for editing
            </a>
            <form
              key={params.toString()}
              className={ui.search}
              role="search"
              onSubmit={(event) => {
                event.preventDefault();
                const next = new URLSearchParams();
                if (source) next.set('source_id', source);
                for (const [name, raw] of new FormData(event.currentTarget)) {
                  const value = String(raw).trim();
                  if (value) next.set(name, value);
                }
                setParams(next);
              }}
            >
              <label htmlFor="set-search">
                Search Sets by title, ID, or code
              </label>
              <div className={ui.inline}>
                <TextInput
                  key={`search:${q}`}
                  defaultValue={q}
                  type="search"
                  name="q"
                  id="set-search"
                  maxLength={200}
                />
                <label htmlFor="set-state-filter">State</label>
                <SelectControl
                  key={`state:${status}`}
                  id="set-state-filter"
                  name="status"
                  defaultValue={status}
                >
                  {!status && (
                    <option disabled value="">
                      Active and inactive (default)
                    </option>
                  )}
                  <option value="all">All</option>
                  {(contract.states ?? []).map((state) => (
                    <option key={state} value={state}>
                      {state.charAt(0).toUpperCase() + state.slice(1)}
                    </option>
                  ))}
                </SelectControl>
                <label htmlFor="set-tag-filter">Tag</label>
                <TextInput
                  id="set-tag-filter"
                  name="tag"
                  defaultValue={params.get('tag') ?? ''}
                />
                <label htmlFor="set-sort">Sort by</label>
                <SelectControl
                  id="set-sort"
                  name="sort"
                  defaultValue={params.get('sort') ?? 'title'}
                >
                  {Object.entries(sortLabels).map(([key, label]) => (
                    <option key={key} value={key}>
                      {label}
                    </option>
                  ))}
                </SelectControl>
                <label htmlFor="set-direction">Direction</label>
                <SelectControl
                  id="set-direction"
                  name="direction"
                  defaultValue={params.get('direction') ?? 'asc'}
                >
                  <option value="asc">Ascending</option>
                  <option value="desc">Descending</option>
                </SelectControl>
              </div>
              <div className={ui.inline}>
                {Object.entries(activityDateLabels).map(([field, label]) => (
                  <fieldset key={field} className={ui.inline}>
                    <legend>{label}</legend>
                    {['from', 'to'].map((bound) => {
                      const name = field + '_' + bound;
                      return (
                        <label key={name}>
                          {bound === 'from' ? 'From' : 'To'}
                          <TextInput
                            type="date"
                            aria-label={label + ' ' + bound}
                            name={name}
                            defaultValue={params.get(name) ?? ''}
                          />
                        </label>
                      );
                    })}
                  </fieldset>
                ))}
                <ActionButton className={ui.secondary}>Search</ActionButton>
              </div>
            </form>
            <Load<Page<SetRecord>> key={revision} url={`${setBase}?${query}`}>
              {(page) => (
                <>
                  {contract.can_delete && (
                    <CatalogDeletion
                      kind="sets"
                      ids={selected}
                      done={() => {
                        setSelected([]);
                        setRevision(revision + 1);
                        if (offset) {
                          const next = new URLSearchParams(params);
                          next.delete('offset');
                          setParams(next);
                        }
                      }}
                    />
                  )}
                  {page.items.length ? (
                    <div
                      className={ui.tableRegion}
                      role="region"
                      aria-label="Set results"
                      tabIndex={0}
                    >
                      <DataTable>
                        <thead>
                          <tr>
                            {contract.can_delete && <th scope="col">Select</th>}
                            <th scope="col">Title / Set ID</th>
                            <th scope="col">Source</th>
                            <th scope="col">Code</th>
                            <th scope="col">Legacy code</th>
                            <th scope="col">Status</th>
                            <th scope="col">Tags</th>
                            {Object.values(activityDateLabels).map((label) => (
                              <th key={label} scope="col">
                                {label}
                              </th>
                            ))}
                            <th scope="col">Updated</th>
                          </tr>
                        </thead>
                        <tbody>
                          {page.items.map((item) => (
                            <tr key={item.set_id}>
                              {contract.can_delete && (
                                <td>
                                  <input
                                    type="checkbox"
                                    aria-label={`Select ${item.title}`}
                                    checked={selected.includes(item.set_id)}
                                    onChange={(e) =>
                                      setSelected(
                                        e.target.checked
                                          ? [...selected, item.set_id]
                                          : selected.filter(
                                              (id) => id !== item.set_id
                                            )
                                      )
                                    }
                                  />
                                </td>
                              )}
                              <th scope="row">
                                <Link
                                  to={`/sets/${encodeId(item.set_id)}?${params}`}
                                >
                                  {item.title}
                                </Link>
                                <small className={ui.code}>{item.set_id}</small>
                              </th>
                              <td>
                                {item.source_deleted ? (
                                  <span>{item.source_title} (deleted)</span>
                                ) : (
                                  <Link
                                    to={`/sources/${encodeId(item.source_id)}`}
                                  >
                                    {item.source_title}
                                  </Link>
                                )}
                              </td>
                              <td>{item.code || '—'}</td>
                              <td>{item.legacy_code || '—'}</td>
                              <td>{item.status}</td>
                              <td>
                                <ul>
                                  {item.tags?.map((tag) => (
                                    <li key={tag}>{tag}</li>
                                  ))}
                                </ul>
                              </td>
                              {(
                                Object.keys(
                                  activityDateLabels
                                ) as (keyof typeof activityDateLabels)[]
                              ).map((key) => (
                                <td key={key}>{item[key] || '—'}</td>
                              ))}
                              <td>
                                <time dateTime={item.updated_at}>
                                  {new Date(
                                    item.updated_at
                                  ).toLocaleDateString()}
                                </time>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </DataTable>
                    </div>
                  ) : (
                    <p>No Sets found. Try a different search.</p>
                  )}
                  <Pages
                    page={page}
                    label="Set pages"
                    change={(offset) => {
                      const next = new URLSearchParams(params);
                      next.set('offset', String(offset));
                      setParams(next);
                    }}
                  />
                </>
              )}
            </Load>
          </>
        )}
      </Load>
    </main>
  );
}
export function SetHistory({ id }: { id: string }) {
  const [offset, setOffset] = useState(0);
  type Entry = {
    id: string;
    action: string;
    outcome: string;
    actor_display_name: string;
    occurred_at: string;
    details: { fields?: string[] };
  };
  return (
    <section
      className="rounded-lg border border-border bg-surface p-4 shadow-xs"
      aria-labelledby="set-history"
    >
      <h2 id="set-history">Set history</h2>
      <Load<Page<Entry>>
        url={`${setBase}/${encodeURIComponent(id)}/activity?offset=${offset}&limit=20`}
      >
        {(page) => (
          <>
            {page.items.length ? (
              <CompactActivity entries={page.items} />
            ) : (
              <p>No Set history.</p>
            )}
            <Pages label="Set history pages" page={page} change={setOffset} />
          </>
        )}
      </Load>
    </section>
  );
}
