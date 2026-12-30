import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Link, useNavigate, useParams } from 'react-router';
import { request, type Page } from '../api';
import { Load, Pages } from '../sources/SourceBrowse';
import { ActionButton, DataTable, SelectControl } from '../ui/controls';
import { ui } from '../ui/styles';
import { resourcePath } from '../urlIds';
import { DraftBoundary } from '../work/DraftBoundary';
import { useCommand } from '../work/useCommand';
import { FieldControl, type Field } from './ResourceEditor';
import { PublicationBadge } from './ResourcePublication';

const base = '/api/v1/admin/resource-bulk-actions';
const historyPath = '/resource-bulk-actions';
const pageSize = 25;
type Summary = {
  id: string;
  selection_id: string;
  reverts: string | null;
  created_at: string;
  actor_name: string;
  applied_at: string | null;
  applied_by: string | null;
  field_labels: Record<string, string>;
};
type Item = {
  resource_id: string;
  publication_state: string | null;
  before_version: number;
  after_version: number | null;
  status: string;
  reason?: string | null;
  changes: Record<string, { before: unknown; after: unknown }>;
};
type Detail = Page<Item> &
  Summary & {
    warnings?: Record<string, number>;
    skip_reasons?: Record<string, number>;
    totals: Record<string, number>;
  };
const statuses: Record<string, string> = {
  ready: 'Ready',
  changed: 'Changed',
  unchanged: 'Unchanged',
  conflict: 'Version or Set changed',
  read_only: 'Read-only',
  active_job: 'Active job',
};
function display(value: unknown): string {
  if (value === null) return 'Not supplied';
  if (Array.isArray(value))
    return value.length ? JSON.stringify(value) : 'Empty list';
  return value === '' ? 'Empty text' : String(value);
}
function Heading({ children }: { children: string }) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => heading.current?.focus(), [children]);
  return (
    <h1 ref={heading} tabIndex={-1}>
      {children}
    </h1>
  );
}

export function BulkEditPage() {
  const { selectionId } = useParams();
  return (
    <main className={ui.page} id="main-content">
      <Link className={ui.backLink} to={`/resources/selections/${selectionId}`}>
        ← Saved selection
      </Link>
      <Heading>Bulk edit Resources</Heading>
      <Load<{
        fields: Field[];
        can_bulk_edit: boolean;
      }> url="/api/v1/admin/contracts/resources">
        {(contract) =>
          contract.can_bulk_edit ? (
            <DraftBoundary>
              <EditForm
                key={selectionId}
                id={selectionId!}
                fields={contract.fields}
              />
            </DraftBoundary>
          ) : (
            <p className={ui.notice}>Bulk edit permission is required.</p>
          )
        }
      </Load>
    </main>
  );
}

type Operation = 'replace' | 'append' | 'remove' | 'clear';
type FieldEdit = { operation: Operation; value?: unknown };
const listHelp = {
  replace: 'Replace the entire list on each Resource.',
  append:
    'Add missing values at the end. Skip duplicates and keep the existing order.',
  remove: 'Remove every exact match. Keep all other values.',
  clear: 'Remove all values from this field.',
};
function incomplete({ operation, value }: FieldEdit) {
  if (operation === 'clear') return false;
  if (value === undefined) return true;
  return (
    Array.isArray(value) &&
    (!value.length || value.some((v) => String(v).trim() === ''))
  );
}
function EditForm({ id, fields }: { id: string; fields: Field[] }) {
  const command = useCommand();
  const navigate = useNavigate();
  const [edits, setEdits] = useState<Record<string, FieldEdit>>({});
  const remaining = fields.filter((field) => !(field.name in edits));
  function change(name: string, patch: FieldEdit) {
    command.formProps.onChange();
    setEdits((current) => ({ ...current, [name]: patch }));
  }
  async function preview(event: FormEvent) {
    event.preventDefault();
    const values: Record<string, unknown> = {};
    const append_values: Record<string, unknown> = {};
    const remove_values: Record<string, unknown> = {};
    const clear_fields: string[] = [];
    for (const [name, edit] of Object.entries(edits)) {
      if (edit.operation === 'clear') clear_fields.push(name);
      else if (edit.operation === 'append') append_values[name] = edit.value;
      else if (edit.operation === 'remove') remove_values[name] = edit.value;
      else values[name] = edit.value;
    }
    try {
      const result = await command.run<{ id: string }>(base, 'POST', {
        selection_id: id,
        values,
        clear_fields,
        ...(Object.keys(append_values).length && { append_values }),
        ...(Object.keys(remove_values).length && { remove_values }),
      });
      navigate(`${historyPath}/${result.id}`);
    } catch {
      /* Keep proposed values and the retry key. */
    }
  }
  return (
    <form
      className={`${ui.form} max-w-4xl`}
      onSubmit={preview}
      onReset={() => {
        setEdits({});
        command.formProps.onReset();
      }}
    >
      <fieldset disabled={command.busy}>
        <p>
          Choose fields to edit on the selected Resources. You can edit drafts
          and, with permission, published Resources. Changes to published
          metadata will appear on the Geoportal after confirmation.
        </p>
        {Object.entries(edits).map(([name, edit]) => {
          const field = fields.find((f) => f.name === name)!;
          const list = field.kind === 'list' || field.kind === 'integer_list';
          return (
            <fieldset
              key={name}
              className="mb-4 rounded-md border border-border p-4"
            >
              <legend className="px-1 font-semibold">{field.label}</legend>
              {list && (
                <div className="mb-3">
                  <label className={ui.field}>
                    Action for {field.label.toLowerCase()}
                    <SelectControl
                      value={edit.operation}
                      onChange={(e) =>
                        change(name, {
                          ...edit,
                          operation: e.target.value as Operation,
                        })
                      }
                    >
                      <option value="replace">Replace all values</option>
                      <option value="append">Append values</option>
                      <option value="remove">Remove matching values</option>
                      {!field.required && (
                        <option value="clear">Clear all values</option>
                      )}
                    </SelectControl>
                  </label>
                  <p className="mt-1 text-sm text-text-secondary">
                    {listHelp[edit.operation]}
                    {edit.operation === 'remove' &&
                      field.kind === 'list' &&
                      ' Capitalization and spaces must match.'}
                  </p>
                </div>
              )}
              {edit.operation !== 'clear' && (
                <>
                  {!list && (
                    <label
                      className={ui.field}
                      htmlFor={`resource-field-${name}`}
                    >
                      New {field.label.toLowerCase()}
                    </label>
                  )}
                  <FieldControl
                    field={field}
                    addLabel={
                      edit.operation === 'remove'
                        ? 'Enter a value to remove'
                        : undefined
                    }
                    value={edit.value}
                    change={(value) => change(name, { ...edit, value })}
                  />
                </>
              )}
              <div className="mt-2 flex items-center gap-4">
                {!list && !field.required && (
                  <label className={ui.checkbox}>
                    <input
                      className="form-checkbox"
                      type="checkbox"
                      checked={edit.operation === 'clear'}
                      onChange={(e) =>
                        change(name, {
                          ...edit,
                          operation: e.target.checked ? 'clear' : 'replace',
                        })
                      }
                    />
                    Clear {field.label.toLowerCase()}
                  </label>
                )}
                <ActionButton
                  type="button"
                  className={ui.textAction}
                  onClick={() => {
                    const next = { ...edits };
                    delete next[name];
                    setEdits(next);
                    command.formProps.onChange();
                  }}
                >
                  Remove {field.label.toLowerCase()} from edit
                </ActionButton>
              </div>
            </fieldset>
          );
        })}
        {remaining.length > 0 && (
          <label className={ui.field}>
            Add a field
            <SelectControl
              value=""
              onChange={(e) => {
                change(e.target.value, { operation: 'replace' });
              }}
            >
              <option value="" disabled>
                Choose a field
              </option>
              {remaining.map((field) => (
                <option key={field.name} value={field.name}>
                  {field.label}
                </option>
              ))}
            </SelectControl>
          </label>
        )}
        <div className={ui.actions}>
          <ActionButton
            className={ui.primary}
            type="submit"
            disabled={
              !Object.keys(edits).length ||
              Object.values(edits).some(incomplete)
            }
          >
            Preview changes
          </ActionButton>
          {command.feedback}
        </div>
      </fieldset>
    </form>
  );
}

export function BulkHistoryPage() {
  const [offset, setOffset] = useState(0);
  return (
    <main id="main-content" className={ui.page}>
      <Link to="/resources" className={ui.backLink}>
        ← Resources
      </Link>
      <Heading>Bulk edit history</Heading>
      <Load<Page<Summary>> url={`${base}?offset=${offset}&limit=${pageSize}`}>
        {(page) => (
          <>
            {page.total === 0 ? (
              <p>No bulk edits yet.</p>
            ) : (
              <DataTable>
                <caption className="sr-only">Bulk edit history</caption>
                <thead>
                  <tr>
                    <th>Action</th>
                    <th>Fields</th>
                    <th>Staff</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {page.items.map((action) => (
                    <tr key={action.id}>
                      <th scope="row">
                        <Link to={`${historyPath}/${action.id}`}>
                          {action.reverts ? 'Revert' : 'Edit'} ·{' '}
                          {new Date(
                            action.applied_at ?? action.created_at
                          ).toLocaleString()}
                        </Link>
                      </th>
                      <td>{Object.values(action.field_labels).join(', ')}</td>
                      <td>{action.applied_by ?? action.actor_name}</td>
                      <td>{action.applied_at ? 'Confirmed' : 'Preview'}</td>
                    </tr>
                  ))}
                </tbody>
              </DataTable>
            )}
            <Pages
              label="Bulk edit history pages"
              page={page}
              change={setOffset}
            />
          </>
        )}
      </Load>
    </main>
  );
}

export function BulkReviewPage() {
  const { actionId } = useParams();
  return <Review key={actionId} id={actionId!} />;
}
function Review({ id }: { id: string }) {
  const [offset, setOffset] = useState(0);
  const [revision, setRevision] = useState(0);
  return (
    <main id="main-content" className={ui.page}>
      <Link className={ui.backLink} to={historyPath}>
        ← Bulk edit history
      </Link>
      <Load<Detail>
        key={revision}
        url={`${base}/${id}?offset=${offset}&limit=${pageSize}`}
      >
        {(data) => (
          <>
            <Heading>
              {data.applied_at
                ? 'Bulk edit results'
                : data.reverts
                  ? 'Preview revert'
                  : 'Preview bulk edit'}
            </Heading>
            <p>
              {data.applied_at ? 'Confirmed' : 'Prepared'} by{' '}
              {data.applied_by ?? data.actor_name} ·{' '}
              {new Date(data.applied_at ?? data.created_at).toLocaleString()}
            </p>
            <p>Fields: {Object.values(data.field_labels).join(', ')}</p>
            <Link to={`/resources/selections/${data.selection_id}`}>
              View saved selection
            </Link>
            {data.reverts && (
              <Link to={`${historyPath}/${data.reverts}`}>
                View original edit
              </Link>
            )}
            <p role="status">
              {data.total} Resources ·{' '}
              {Object.entries(data.totals)
                .map(([state, count]) => `${statuses[state]}: ${count}`)
                .join(' · ')}
            </p>
            {!data.applied_at && (
              <p>
                Confirmation updates only Resources marked Ready that still have
                the reviewed version and remain editable. Publication states
                stay the same. Published changes will appear on the Geoportal.
              </p>
            )}
            {Object.entries(data.warnings ?? {}).map(([message, count]) => (
              <p key={message} className={ui.notice}>
                {message} ({count})
              </p>
            ))}
            {Object.keys(data.skip_reasons ?? {}).length > 0 && (
              <section className={ui.notice} aria-label="Skipped Resources">
                <strong>
                  {data.applied_at ? 'Skipped' : 'Will be skipped'}
                </strong>
                <ul className="mt-1 list-disc pl-5">
                  {Object.entries(data.skip_reasons ?? {}).map(
                    ([reason, count]) => (
                      <li key={reason}>
                        {count.toLocaleString()} · {reason}
                      </li>
                    )
                  )}
                </ul>
              </section>
            )}
            <ActionControls
              data={data}
              refresh={() => setRevision((v) => v + 1)}
            />
            <div className={ui.tableRegion}>
              <DataTable>
                <caption className="sr-only">
                  Per-Resource versions and proposed field changes
                </caption>
                <thead>
                  <tr>
                    <th>Resource</th>
                    <th>Version</th>
                    <th>Outcome</th>
                    <th>Field changes</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((row) => (
                    <tr key={row.resource_id}>
                      <th scope="row">
                        <Link to={resourcePath(row.resource_id)}>
                          {row.resource_id}
                        </Link>
                        {row.publication_state && (
                          <div className="mt-1">
                            <span className="sr-only">Current state </span>
                            <PublicationBadge state={row.publication_state} />
                          </div>
                        )}
                      </th>
                      <td>
                        {row.before_version}
                        {row.after_version !== null &&
                          ` → ${row.after_version}`}
                      </td>
                      <td>
                        {statuses[row.status]}
                        {row.reason && (
                          <p className="mt-1 text-sm text-text-secondary">
                            {row.reason}
                          </p>
                        )}
                      </td>
                      <td>
                        {Object.entries(row.changes).map(([name, c]) => (
                          <div key={name} className="mb-2 break-words">
                            <strong>{data.field_labels[name]}</strong>
                            <div>Before: {display(c.before)}</div>
                            <div>
                              {row.status === 'changed' ? 'After' : 'Proposed'}:{' '}
                              {display(c.after)}
                            </div>
                          </div>
                        ))}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </DataTable>
            </div>
            <Pages label="Bulk action records" page={data} change={setOffset} />
          </>
        )}
      </Load>
    </main>
  );
}
function ActionControls({
  data,
  refresh,
}: {
  data: Detail;
  refresh: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const alert = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    if (error) alert.current?.focus();
  }, [error]);
  const key = useRef<string | null>(null);
  const navigate = useNavigate();
  const undo = Boolean(data.applied_at);
  async function run() {
    setBusy(true);
    setError('');
    key.current ??= crypto.randomUUID();
    try {
      const result = await request<{ id: string }>(
        `${base}/${data.id}/${undo ? 'reversions' : 'confirmation'}`,
        {
          method: undo ? 'POST' : 'PUT',
          headers: {
            'Content-Type': 'application/json',
            'X-GEOMG-Request': '1',
            'Idempotency-Key': key.current,
          },
          ...(undo ? {} : { body: JSON.stringify({ confirmed: true }) }),
        }
      );
      if (undo) navigate(`${historyPath}/${result.id}`);
      else refresh();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }
  if (undo ? data.reverts || !data.totals.changed : !data.totals.ready)
    return null;
  return (
    <div className="my-4">
      <ActionButton
        type="button"
        className={ui.primary}
        disabled={busy}
        onClick={() => void run()}
      >
        {undo
          ? 'Preview revert'
          : data.reverts
            ? `Confirm revert for ${data.totals.ready} Resources`
            : `Confirm changes to ${data.totals.ready} Resources`}
      </ActionButton>
      {error && (
        <p role="alert" tabIndex={-1} ref={alert} className={ui.error}>
          {error}
        </p>
      )}
    </div>
  );
}
