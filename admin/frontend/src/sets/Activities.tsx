import { useRef, useState, type FormEvent } from 'react';
import { Link, useSearchParams } from 'react-router';
import { request, type Page } from '../api';
import { Load, Pages } from '../sources/SourceBrowse';
import {
  ActionButton,
  DataTable,
  SelectControl,
  TextArea,
  TextInput,
} from '../ui/controls';
import { ui } from '../ui/styles';
import { encodeId } from '../urlIds';
import { setBase, type SetContract } from './api';

const base = '/api/v1/admin/activities';
type Entry = {
  activity_id: string;
  set_id: string;
  set_title: string;
  lock_version: number;
  date: string;
  activity_type: string;
  notes: string | null;
  new_records: number | null;
  retired_records: number | null;
};
type Editing = { action: 'add' } | { action: 'edit' | 'delete'; entry: Entry };

function Table({
  page,
  acrossSets,
  edit,
  changePage,
}: {
  page: Page<Entry>;
  acrossSets?: boolean;
  edit?: (edit: Editing) => void;
  changePage: (offset: number) => void;
}) {
  return (
    <>
      {page.items.length ? (
        <div
          className={ui.tableRegion}
          role="region"
          aria-label="Activities table"
          tabIndex={0}
        >
          <DataTable>
            <thead>
              <tr>
                <th scope="col">Date</th>
                {acrossSets && <th scope="col">Set</th>}
                <th scope="col">Activity Type</th>
                <th scope="col">Notes</th>
                <th scope="col">New Records</th>
                <th scope="col">Retired Records</th>
                {edit && <th scope="col">Actions</th>}
              </tr>
            </thead>
            <tbody>
              {page.items.map((entry) => (
                <tr key={entry.activity_id}>
                  <td>
                    <time dateTime={entry.date}>{entry.date}</time>
                  </td>
                  {acrossSets && (
                    <td>
                      <Link to={'/sets/' + encodeId(entry.set_id)}>
                        {entry.set_title}
                      </Link>
                    </td>
                  )}
                  <td className="capitalize">{entry.activity_type}</td>
                  <td className="whitespace-pre-wrap [overflow-wrap:anywhere]">
                    {entry.notes || '—'}
                  </td>
                  <td>{entry.new_records ?? '—'}</td>
                  <td>{entry.retired_records ?? '—'}</td>
                  {edit && (
                    <td>
                      <ActionButton
                        className={ui.textAction}
                        onClick={() => edit({ action: 'edit', entry })}
                      >
                        Edit
                      </ActionButton>
                      <ActionButton
                        className={ui.textAction}
                        onClick={() => edit({ action: 'delete', entry })}
                      >
                        Delete
                      </ActionButton>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </DataTable>
        </div>
      ) : (
        <p>
          {acrossSets
            ? 'No activities match these filters.'
            : 'No activities recorded for this Set.'}
        </p>
      )}
      <Pages page={page} change={changePage} label="Activity pages" />
    </>
  );
}

function ActivityForm({
  editing,
  types,
  url,
  cancel,
  saved,
}: {
  editing: Editing;
  types: string[];
  url: string;
  cancel: () => void;
  saved: () => void;
}) {
  const entry = editing.action === 'add' ? null : editing.entry;
  const removing = editing.action === 'delete';
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const receipt = useRef<{ body: string; key: string } | null>(null);
  const now = new Date();
  const today = new Date(now.getTime() - now.getTimezoneOffset() * 60000)
    .toISOString()
    .slice(0, 10);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const count = (name: string) =>
      data.get(name) ? Number(data.get(name)) : null;
    const body = JSON.stringify({
      ...(entry && { lock_version: entry.lock_version }),
      ...(!removing && {
        date: data.get('date'),
        activity_type: data.get('activity_type'),
        notes: data.get('notes') || null,
        new_records: count('new_records'),
        retired_records: count('retired_records'),
      }),
    });
    if (receipt.current?.body !== body)
      receipt.current = { body, key: crypto.randomUUID() };
    setBusy(true);
    setError('');
    try {
      await request(entry ? url + '/' + entry.activity_id : url, {
        method: removing ? 'DELETE' : entry ? 'PUT' : 'POST',
        body,
        headers: {
          'Content-Type': 'application/json',
          'X-GEOMG-Request': '1',
          'Idempotency-Key': receipt.current.key,
        },
      });
      saved();
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const heading = removing
    ? 'Delete activity'
    : entry
      ? 'Edit activity'
      : 'Add activity';
  return (
    <form onSubmit={submit} aria-label={heading} className={ui.form}>
      <h3>{heading}</h3>
      <fieldset disabled={busy} className={ui.fieldGrid}>
        {removing ? (
          <p>
            Delete the {entry?.activity_type} activity dated {entry?.date}?{' '}
            {entry?.notes}
          </p>
        ) : (
          <>
            <label className={ui.field}>
              Date
              <TextInput
                name="date"
                type="date"
                required
                defaultValue={entry?.date ?? today}
              />
            </label>
            <label className={ui.field}>
              Activity Type
              <SelectControl
                name="activity_type"
                required
                defaultValue={entry?.activity_type ?? ''}
              >
                <option value="">Choose a type</option>
                {types.map((type) => (
                  <option key={type} value={type}>
                    {type}
                  </option>
                ))}
              </SelectControl>
            </label>
            <label className={ui.field + ' md:col-span-2'}>
              Notes
              <TextArea name="notes" defaultValue={entry?.notes ?? ''} />
            </label>
            <label className={ui.field}>
              New Records
              <TextInput
                name="new_records"
                type="number"
                min="0"
                max="2147483647"
                step="1"
                defaultValue={entry?.new_records ?? ''}
              />
            </label>
            <label className={ui.field}>
              Retired Records
              <TextInput
                name="retired_records"
                type="number"
                min="0"
                max="2147483647"
                step="1"
                defaultValue={entry?.retired_records ?? ''}
              />
            </label>
          </>
        )}
      </fieldset>
      {error && (
        <p role="alert" className={ui.error}>
          {error}
        </p>
      )}
      <div className={ui.actions}>
        <ActionButton type="submit" disabled={busy} className={ui.primary}>
          {removing ? 'Confirm deletion' : 'Save activity'}
        </ActionButton>
        <ActionButton type="button" disabled={busy} onClick={cancel}>
          Cancel
        </ActionButton>
      </div>
    </form>
  );
}

export function SetActivityLog({
  setId,
  contract,
  changed,
}: {
  changed?: () => void;
  setId: string;
  contract: SetContract;
}) {
  const [editing, setEditing] = useState<Editing | null>(null);
  const [offset, setOffset] = useState(0);
  const [revision, setRevision] = useState(0);
  const [message, setMessage] = useState('');
  const url = setBase + '/' + encodeURIComponent(setId) + '/activities';
  return (
    <section className={ui.panel} aria-label="Activity Log">
      <div className={ui.toolbar}>
        <h2>Activity Log</h2>
        {contract.update && !editing && (
          <ActionButton
            className={ui.primary}
            onClick={() => {
              setMessage('');
              setEditing({ action: 'add' });
            }}
          >
            Add Activity
          </ActionButton>
        )}
      </div>
      {editing && (
        <ActivityForm
          editing={editing}
          types={contract.activity_types}
          url={url}
          cancel={() => setEditing(null)}
          saved={() => {
            setMessage(
              editing.action === 'delete'
                ? 'Activity deleted.'
                : 'Activity saved.'
            );
            setEditing(null);
            setOffset(0);
            setRevision((v) => v + 1);
            changed?.();
          }}
        />
      )}
      {message && <p role="status">{message}</p>}
      <Load<Page<Entry>>
        key={revision}
        url={url + '?offset=' + offset + '&limit=25'}
      >
        {(page) => (
          <Table
            page={page}
            edit={
              contract.update && !editing
                ? (change) => {
                    setMessage('');
                    setEditing(change);
                  }
                : undefined
            }
            changePage={setOffset}
          />
        )}
      </Load>
    </section>
  );
}

export function ActivitiesPage() {
  const [params, setParams] = useSearchParams();
  const query = new URLSearchParams(params);
  query.set('limit', '25');
  return (
    <main id="main-content" className={ui.page}>
      <h1>Activities</h1>
      <Load<SetContract> url="/api/v1/admin/contracts/sets">
        {(contract) =>
          contract.activity_read ? (
            <>
              <form
                className={ui.search}
                aria-label="Activity filters"
                key={params.toString()}
                onSubmit={(event) => {
                  event.preventDefault();
                  const next = new URLSearchParams();
                  for (const [name, value] of new FormData(event.currentTarget))
                    if (value) next.set(name, String(value));
                  setParams(next);
                }}
              >
                <div className="flex flex-wrap items-end gap-3">
                  <label className={ui.field}>
                    Set
                    <Load<{ set_id: string; title: string }[]>
                      url={base + '/sets'}
                    >
                      {(sets) => (
                        <SelectControl
                          name="set_id"
                          defaultValue={params.get('set_id') ?? ''}
                        >
                          <option value="">All Sets</option>
                          {sets.map((set) => (
                            <option key={set.set_id} value={set.set_id}>
                              {set.title}
                            </option>
                          ))}
                        </SelectControl>
                      )}
                    </Load>
                  </label>
                  <label className={ui.field}>
                    Activity Type
                    <SelectControl
                      name="activity_type"
                      defaultValue={params.get('activity_type') ?? ''}
                    >
                      <option value="">All types</option>
                      {contract.activity_types.map((type) => (
                        <option key={type}>{type}</option>
                      ))}
                    </SelectControl>
                  </label>
                  <label className={ui.field}>
                    From
                    <TextInput
                      type="date"
                      name="date_from"
                      defaultValue={params.get('date_from') ?? ''}
                    />
                  </label>
                  <label className={ui.field}>
                    Through
                    <TextInput
                      type="date"
                      name="date_to"
                      defaultValue={params.get('date_to') ?? ''}
                    />
                  </label>
                  <label className={ui.field}>
                    Date order
                    <SelectControl
                      name="order"
                      defaultValue={params.get('order') ?? 'desc'}
                    >
                      <option value="desc">Newest first</option>
                      <option value="asc">Oldest first</option>
                    </SelectControl>
                  </label>
                  <ActionButton className={ui.primary}>
                    Apply filters
                  </ActionButton>
                </div>
              </form>
              <Load<Page<Entry>> url={base + '?' + query}>
                {(page) => (
                  <Table
                    page={page}
                    acrossSets
                    changePage={(offset) => {
                      const next = new URLSearchParams(params);
                      next.set('offset', String(offset));
                      setParams(next);
                    }}
                  />
                )}
              </Load>
            </>
          ) : (
            <p>Activities require Set activity read access.</p>
          )
        }
      </Load>
    </main>
  );
}
