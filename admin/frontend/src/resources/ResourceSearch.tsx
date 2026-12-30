import { useEffect, useId, useRef, useState } from 'react';
import { request } from '../api';
import { ui } from '../ui/styles';
import { ActionButton, SelectControl, TextInput } from '../ui/controls';
import {
  booleans,
  ranges,
  readClauses,
  removeClause,
  suggestionContext,
  writeClauses,
  type Clause,
} from './resourceQuery';

type Field = { field: string; label: string };
type Row = Clause & { id: number };
const textFields = [
  { field: 'all_fields', label: 'All Fields' },
  { field: 'id', label: 'Resource ID' },
  { field: 'title', label: 'Title' },
  { field: 'description', label: 'Description' },
];
const shortcuts = [
  { field: 'imports', label: 'Import ID' },
  { field: 'code', label: 'Code' },
  { field: 'date_accessioned', label: 'Date Range' },
  { field: 'publication', label: 'Publication Status' },
];
const base = '/api/v1/admin/resources/facets';

function valueLabel(row: Clause) {
  if (row.from || row.to) return `${row.from || 'Any'} – ${row.to || 'Any'}`;
  if (booleans.includes(row.f)) return row.q === 'true' ? 'Yes' : 'No';
  return row.q || 'Unmapped';
}

export function ResourceSearch({
  q,
  filters,
  setId,
  revision,
  change,
}: {
  q: string;
  filters: string;
  setId: string;
  revision: number;
  change: (keyword: string, filters: string) => void;
}) {
  const [keyword, setKeyword] = useState(q);
  const [facets, setFacets] = useState<Field[]>([]);
  const [error, setError] = useState(false);
  const [rows, setRows] = useState<Row[] | null>(null);
  const nextId = useRef(0);
  const toggle = useRef<HTMLButtonElement>(null);
  const applied = readClauses(filters);
  const fields = [
    ...textFields,
    ...facets,
    ...shortcuts
      .filter((s) => !facets.some((f) => f.field === s.field))
      .map((s) =>
        s.field === 'date_accessioned' ? { ...s, label: 'Date Accessioned' } : s
      ),
    { field: 'year_range', label: 'Year Range' },
  ];

  useEffect(() => {
    const controller = new AbortController();
    request<Field[]>(base, { signal: controller.signal })
      .then((data) => {
        if (Array.isArray(data)) setFacets(data);
      })
      .catch(() => {
        if (!controller.signal.aborted) setError(true);
      });
    return () => controller.abort();
  }, []);

  function newRow(row: Clause = { op: 'AND', f: 'all_fields', q: '' }): Row {
    return { ...row, id: nextId.current++ };
  }
  function open(index = 0) {
    setRows(applied.length ? applied.map(newRow) : [newRow()]);
    requestAnimationFrame(() =>
      document.getElementById(`resource-field-${index}`)?.focus()
    );
  }
  function shortcut(f: string) {
    const draft = rows ?? applied.map(newRow);
    let index = draft.findIndex((row) =>
      f === 'date_accessioned' ? row.f.startsWith('date_') : row.f === f
    );
    if (index === -1) {
      const blank = draft.findIndex(
        (row) => row.f === 'all_fields' && !row.q?.trim()
      );
      index = blank === -1 ? draft.length : blank;
      const next = [...draft];
      next[index] = newRow({ f, op: draft[index]?.op ?? 'AND', q: '' });
      setRows(next);
    } else {
      setRows(draft);
    }
    const target = index;
    requestAnimationFrame(() =>
      document.getElementById(`resource-value-${target}`)?.focus()
    );
  }
  function close() {
    setRows(null);
    toggle.current?.focus();
  }
  function update(row: Row, next: Clause) {
    setRows(
      (current) =>
        current?.map((item) =>
          item.id === row.id ? { ...next, id: row.id } : item
        ) ?? null
    );
  }
  function label(f: string) {
    return (
      fields.find((item) => item.field === f)?.label ?? f.replaceAll('_', ' ')
    );
  }
  const chip =
    'inline-flex min-w-0 max-w-full items-stretch overflow-hidden rounded-md border border-active/25 bg-active-soft text-sm text-primary';
  return (
    <form
      role="search"
      aria-label="Search Resources"
      className="mb-5 space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        change(keyword.trim(), rows ? writeClauses(rows) : filters);
        if (rows) close();
      }}
    >
      <div className="flex flex-wrap items-center gap-2">
        <TextInput
          className="min-w-44 flex-1"
          aria-label="Search keywords or Resource ID"
          placeholder="Search keywords or an ID"
          id="resource-search"
          name="q"
          type="search"
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
          maxLength={200}
        />
        <ActionButton className={ui.primary}>Search</ActionButton>
        <ActionButton
          ref={toggle}
          type="button"
          className={ui.secondary + ' max-sm:w-full'}
          aria-expanded={!!rows}
          aria-controls="advanced-search"
          onClick={() => (rows ? close() : open())}
        >
          <svg
            aria-hidden="true"
            width="18"
            height="18"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinecap="round"
          >
            <path d="M3 7h4m4 0h10M3 17h10m4 0h4" />
            <circle cx="9" cy="7" r="2" />
            <circle cx="15" cy="17" r="2" />
          </svg>
          Advanced Search
        </ActionButton>
      </div>
      <div
        role="group"
        aria-label="Quick filters"
        className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap sm:items-center"
      >
        <span className="hidden mr-1 text-sm font-medium text-text-secondary sm:inline">
          Quick filters
        </span>
        {shortcuts.map(({ field, label }) => (
          <ActionButton
            key={field}
            type="button"
            className="inline-flex min-h-9 items-center justify-between gap-1 rounded-md border border-border bg-surface px-3 py-1 text-left text-sm font-medium text-primary hover:border-active hover:bg-active-soft"
            onClick={() => shortcut(field)}
          >
            {label}
            <svg
              aria-hidden="true"
              width="14"
              height="14"
              viewBox="0 0 16 16"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.7"
            >
              <path d="M3 6l5 5 5-5" />
            </svg>
          </ActionButton>
        ))}
      </div>
      {(q || filters) && (
        <div
          role="group"
          aria-label="Active criteria"
          className="flex flex-wrap items-center gap-2"
        >
          {q && (
            <span className={chip}>
              <ActionButton
                type="button"
                className="px-2 py-1 text-left [overflow-wrap:anywhere] hover:underline"
                onClick={() =>
                  document.getElementById('resource-search')?.focus()
                }
              >
                Keywords: {q}
              </ActionButton>
              <ActionButton
                type="button"
                className="px-2 hover:bg-active/10"
                aria-label="Remove keywords"
                onClick={() => change('', filters)}
              >
                ×
              </ActionButton>
            </span>
          )}
          {applied.map((row, index) => {
            const description = `${label(row.f)}: ${valueLabel(row)}`;
            return (
              <span className={chip} key={index}>
                <ActionButton
                  type="button"
                  className="px-2 py-1 text-left [overflow-wrap:anywhere] hover:underline"
                  aria-label={`Edit ${description}`}
                  onClick={() => open(index)}
                >
                  <strong
                    className={row.op === 'NOT' ? 'text-danger' : 'text-active'}
                  >
                    {row.op}
                  </strong>{' '}
                  {description}
                </ActionButton>
                <ActionButton
                  type="button"
                  className="px-2 hover:bg-active/10"
                  aria-label={`Remove ${description}`}
                  onClick={() =>
                    change(q, writeClauses(removeClause(applied, index)))
                  }
                >
                  ×
                </ActionButton>
              </span>
            );
          })}
          <ActionButton
            type="button"
            className={ui.textAction}
            onClick={() => change('', '')}
          >
            Clear all
          </ActionButton>
        </div>
      )}
      {rows && (
        <section
          id="advanced-search"
          aria-labelledby="builder-title"
          className={ui.panel + ' space-y-4'}
        >
          <div className="flex items-start justify-between gap-2">
            <div>
              <h2 id="builder-title" className="m-0 text-lg text-primary">
                Advanced Search Builder
              </h2>
              <p className="mt-1 mb-0 text-sm text-text-secondary">
                AND adds a requirement. OR adds an alternative to the previous
                requirement. NOT excludes matches from all results.
              </p>
            </div>
            <ActionButton
              type="button"
              className={ui.textAction + ' shrink-0'}
              onClick={close}
            >
              × Close
            </ActionButton>
          </div>
          {error && (
            <p role="alert">Metadata fields unavailable. Reload to retry.</p>
          )}
          {rows.map((row, i) => (
            <div
              key={row.id}
              className="grid grid-cols-2 items-end gap-3 border-b border-border pb-4 md:grid-cols-[minmax(0,3fr)_minmax(0,5fr)_7rem_5rem]"
            >
              <label className={ui.field + ' col-span-2 md:col-span-1'}>
                Field
                <SelectControl
                  id={`resource-field-${i}`}
                  value={row.f}
                  onChange={(e) =>
                    update(row, { op: row.op, f: e.target.value, q: '' })
                  }
                >
                  {!fields.some((item) => item.field === row.f) && (
                    <option value={row.f}>{label(row.f)}</option>
                  )}
                  {fields.map((item) => (
                    <option key={item.field} value={item.field}>
                      {item.field === 'imports'
                        ? 'Import Batch (Import ID)'
                        : item.label}
                    </option>
                  ))}
                </SelectControl>
              </label>
              <div className="col-span-2 min-w-0 md:col-span-1">
                {ranges.includes(row.f) ? (
                  <div className="grid gap-2 sm:grid-cols-2">
                    <label className={ui.field}>
                      From
                      <TextInput
                        id={`resource-value-${i}`}
                        type={row.f === 'year_range' ? 'number' : 'date'}
                        value={row.from ?? ''}
                        max={
                          row.to ||
                          (row.f === 'year_range' ? 2147483647 : '9998-12-31')
                        }
                        onChange={(e) =>
                          update(row, { ...row, from: e.target.value })
                        }
                      />
                    </label>
                    <label className={ui.field}>
                      Through
                      <TextInput
                        type={row.f === 'year_range' ? 'number' : 'date'}
                        value={row.to ?? ''}
                        min={row.from}
                        max={row.f === 'year_range' ? 2147483647 : '9998-12-31'}
                        onChange={(e) =>
                          update(row, { ...row, to: e.target.value })
                        }
                      />
                    </label>
                  </div>
                ) : booleans.includes(row.f) ? (
                  <label className={ui.field}>
                    Value
                    <SelectControl
                      value={row.q}
                      onChange={(e) =>
                        update(row, { ...row, q: e.target.value })
                      }
                    >
                      <option value="">Choose a value</option>
                      <option value="true">Yes</option>
                      <option value="false">No</option>
                    </SelectControl>
                  </label>
                ) : textFields.some((item) => item.field === row.f) ? (
                  <label className={ui.field}>
                    Value
                    <TextInput
                      placeholder="Enter search term"
                      value={row.q}
                      onChange={(e) =>
                        update(row, { ...row, q: e.target.value })
                      }
                    />
                  </label>
                ) : (
                  <FacetInput
                    key={row.f}
                    inputId={`resource-value-${i}`}
                    row={row}
                    context={suggestionContext(rows, i)}
                    q={keyword.trim()}
                    setId={setId}
                    revision={revision}
                    change={(q, exact) => update(row, { ...row, q, exact })}
                  />
                )}
              </div>
              <label className={ui.field}>
                Operator
                <SelectControl
                  value={row.op}
                  onChange={(e) =>
                    update(row, { ...row, op: e.target.value as Clause['op'] })
                  }
                >
                  <option>AND</option>
                  <option>OR</option>
                  <option>NOT</option>
                </SelectControl>
              </label>
              <ActionButton
                type="button"
                className={ui.textAction + ' mb-1 justify-self-end'}
                aria-label={
                  rows.length === 1 ? 'Clear condition' : 'Remove condition'
                }
                onClick={() =>
                  setRows(
                    rows.length === 1 ? [newRow()] : removeClause(rows, i)
                  )
                }
              >
                {rows.length === 1 ? 'Clear' : 'Remove'}
              </ActionButton>
            </div>
          ))}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <ActionButton
              type="button"
              className={ui.secondary + ' border-dashed'}
              onClick={() => setRows([...rows, newRow()])}
            >
              <span aria-hidden="true">+</span> Add Condition
            </ActionButton>
            <div className="flex gap-2">
              <ActionButton
                type="button"
                onClick={() => {
                  setRows([newRow()]);
                  change(q, '');
                }}
              >
                Reset
              </ActionButton>
              <ActionButton className={ui.primary}>Apply</ActionButton>
            </div>
          </div>
        </section>
      )}
    </form>
  );
}

type Suggestion = {
  value: string;
  label: string;
  count: number;
  timestamp?: string | null;
};

function FacetInput({
  inputId,
  row,
  context,
  q,
  setId,
  revision,
  change,
}: {
  inputId: string;
  row: Row;
  context: string;
  q: string;
  setId: string;
  revision: number;
  change: (value: string, exact: boolean) => void;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const [offset, setOffset] = useState(0);
  const [sort, setSort] = useState(
    row.f === 'imports' ? 'recent' : 'count_desc'
  );
  const identifier = row.f === 'imports' || row.f === 'code';
  const [response, setResponse] = useState<{
    url: string;
    items: Suggestion[];
    total?: number;
    more?: boolean;
    error?: boolean;
  }>();
  const params = new URLSearchParams({
    q,
    filters: context || '{}',
    term: row.exact ? '' : (row.q ?? ''),
    limit: '20',
    sort,
    offset: String(offset),
    ...(setId ? { set_id: setId } : {}),
  });
  const url = `${base}/${encodeURIComponent(row.f)}?${params}`;
  const result = response?.url === url ? response : undefined;
  const items = result?.items ?? [];
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      request<{ items: Suggestion[] }>(url, { signal: controller.signal })
        .then((data) => {
          if (!controller.signal.aborted) setResponse({ ...data, url });
        })
        .catch(() => {
          if (!controller.signal.aborted)
            setResponse({ url, items: [], error: true });
        });
    }, 200);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [open, url, revision]);

  function select(item: Suggestion) {
    change(item.value, true);
    dismiss();
  }

  function dismiss() {
    setOpen(false);
    setActive(-1);
    setOffset(0);
  }

  function page(next: number) {
    setOffset(next);
    setActive(-1);
    document.getElementById(inputId)?.focus();
  }

  return (
    <div
      className="relative"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) dismiss();
      }}
      onKeyDown={(event) => {
        if (event.key === 'Escape' && open) {
          event.preventDefault();
          document.getElementById(inputId)?.focus();
          dismiss();
        }
      }}
    >
      <label className={ui.field}>
        <span>
          Value
          {(row.exact || row.f === 'publication') && (
            <small> · Exact match</small>
          )}
        </span>
        <TextInput
          id={inputId}
          role="combobox"
          aria-label="Value"
          aria-autocomplete="list"
          autoComplete="off"
          aria-expanded={open}
          aria-controls={open ? id : undefined}
          aria-activedescendant={
            open && items[active] ? `${id}-${active}` : undefined
          }
          placeholder={
            identifier
              ? row.f === 'imports'
                ? 'Find an import ID or choose a batch'
                : 'Find or choose a code'
              : 'Type to search or select from suggestions'
          }
          pattern={row.f === 'year' ? '-?[0-9]+' : undefined}
          title={row.f === 'year' ? 'Enter a whole year' : undefined}
          value={row.exact ? valueLabel(row) : row.q}
          onFocus={() => setOpen(true)}
          onClick={() => setOpen(true)}
          onChange={(e) => {
            setActive(-1);
            setOffset(0);
            change(e.target.value, false);
            setOpen(true);
          }}
          onKeyDown={(event) => {
            if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
              event.preventDefault();
              setOpen(true);
              if (!items.length) return;
              const next =
                event.key === 'ArrowDown'
                  ? (active + 1) % items.length
                  : active <= 0
                    ? items.length - 1
                    : active - 1;
              setActive(next);
              document
                .getElementById(`${id}-${next}`)
                ?.scrollIntoView({ block: 'nearest' });
            } else if (open && event.key === 'Enter' && items[active]) {
              event.preventDefault();
              select(items[active]);
            }
          }}
        />
      </label>
      {open && (
        <div className="absolute z-30 mt-1 w-full rounded-md border border-border bg-surface text-sm shadow-lg">
          {identifier && (
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border p-2">
              <SelectControl
                className="w-auto max-w-full text-xs"
                aria-label="Sort suggestions"
                value={sort}
                onChange={(event) => {
                  setSort(event.target.value);
                  page(0);
                }}
              >
                {row.f === 'imports' && (
                  <option value="recent">Newest first</option>
                )}
                <option value="count_desc">Most results</option>
                <option value="count_asc">Fewest results</option>
                <option value="alpha_asc">A to Z</option>
                <option value="alpha_desc">Z to A</option>
              </SelectControl>
              <span className="text-xs text-text-secondary">
                {!!result?.total &&
                  `${offset + 1}–${offset + items.length} of ${result.total.toLocaleString()}`}
              </span>
            </div>
          )}
          <div
            id={id}
            role="listbox"
            aria-label="Suggestions"
            key={url}
            className="max-h-60 overflow-auto overscroll-contain"
          >
            {!items.length && (
              <div className="p-3 text-text-secondary" role="status">
                {!result
                  ? 'Loading suggestions…'
                  : result.error
                    ? 'Suggestions unavailable. Type a value or reopen to retry.'
                    : 'No suggestions found.'}
              </div>
            )}
            {items.map((item, i) => (
              <div
                key={item.value}
                id={`${id}-${i}`}
                role="option"
                aria-selected={i === active}
                className="flex cursor-pointer items-center justify-between gap-2 px-3 py-2 hover:bg-surface-muted aria-selected:bg-active-soft"
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => select(item)}
              >
                <span className="min-w-0 [overflow-wrap:anywhere]">
                  {item.label}
                  {row.f === 'set' && (
                    <small className="block">{item.value}</small>
                  )}
                  {item.timestamp && (
                    <time
                      className="block text-xs text-text-secondary"
                      dateTime={item.timestamp}
                    >
                      {new Date(item.timestamp).toLocaleString()}
                    </time>
                  )}
                </span>
                <span className={ui.badge}>{item.count.toLocaleString()}</span>
              </div>
            ))}
          </div>
          {(offset > 0 || result?.more) && (
            <div className="flex justify-between border-t border-border p-1">
              <ActionButton
                type="button"
                className={ui.textAction}
                disabled={!offset}
                onClick={() => page(offset - 20)}
              >
                Previous values
              </ActionButton>
              <ActionButton
                type="button"
                className={ui.textAction}
                disabled={!result?.more}
                onClick={() => page(offset + 20)}
              >
                Next values
              </ActionButton>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
