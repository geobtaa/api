import { GroupPublication } from '../resources/GroupPublication';
import { showWorkManagement } from '../config/features';
import { CatalogDeletion } from '../ui/CatalogDeletion';
import { encodeId, decodeId } from '../urlIds';
import { SetActivityLog } from './Activities';
import { SetActions } from './SetActions';
import { ui } from '../ui/styles';
import { TextInput, TextArea, ActionButton } from '../ui/controls';
import { useEffect, useRef, useState } from 'react';
import {
  Link,
  useBeforeUnload,
  useBlocker,
  useNavigate,
  useParams,
  useSearchParams,
} from 'react-router';
import { DiscardDialog } from '../ui/DiscardDialog';
import {
  ApiError,
  request,
  setBase,
  type SetRecord,
  type SetContract,
} from './api';
import { Load } from '../sources/SourceBrowse';
import { SourcePicker } from '../sources/SourcePicker';
import { SetHistory } from './SetBrowse';
import { WorkflowCatalogSelect } from '../workflows/WorkflowCatalogSelect';
function SetDates({ item }: { item: SetRecord }) {
  return Object.entries({
    'Last activity': item.last_activity,
    'Last reviewed': item.last_reviewed,
    'Last harvested': item.last_harvested,
    Created: new Date(item.created_at).toLocaleString(),
    Updated: new Date(item.updated_at).toLocaleString(),
  }).map(([label, value]) => (
    <div key={label}>
      <dt>{label}</dt>
      <dd>{value || '—'}</dd>
    </div>
  ));
}

export function SetPage({
  mode = 'detail',
}: {
  mode?: 'detail' | 'edit' | 'create';
}) {
  const { setId: routeKey } = useParams();
  const setId = decodeId(routeKey ?? '');
  const [revision, setRevision] = useState(0);
  const [activityRevision, setActivityRevision] = useState(0);
  const [params] = useSearchParams();
  return (
    <main id="main-content" className={ui.page}>
      <Link className={ui.backLink} to={`/sets?${params}`}>
        Back to Sets
      </Link>
      <Load<SetContract>
        key={`${mode}:${setId}`}
        url={'/api/v1/admin/contracts/sets'}
      >
        {(contract) =>
          mode === 'create' ? (
            <SetForm initial={null} contract={contract} />
          ) : (
            <Load<SetRecord>
              key={revision}
              refresh={activityRevision}
              url={`${setBase}/${encodeURIComponent(setId!)}`}
            >
              {(item) =>
                mode === 'edit' ? (
                  <SetForm
                    key={item.set_id}
                    initial={item}
                    contract={contract}
                  />
                ) : (
                  <>
                    <p className={ui.kicker}>Set</p>
                    <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
                      <h1 className="m-0 min-w-0 flex-1 basis-80">
                        {item.title}
                      </h1>
                      {contract.can_delete && (
                        <CatalogDeletion
                          kind="sets"
                          ids={[item.set_id]}
                          title={item.title}
                        />
                      )}
                      <SetActions
                        item={item}
                        contract={contract}
                        changed={() => setRevision((value) => value + 1)}
                      />
                      {contract.update && item.status !== 'retired' && (
                        <Link
                          className={ui.secondary}
                          to={`/sets/${encodeId(item.set_id)}/edit?${params}`}
                        >
                          Edit Set
                        </Link>
                      )}
                    </div>
                    <div className="mb-4 flex flex-wrap gap-2">
                      <Link
                        className={ui.secondary}
                        to={`/resources?set_id=${encodeURIComponent(item.set_id)}`}
                      >
                        Resources ({item.resource_count ?? 0})
                      </Link>
                      {contract.workflow_read && (
                        <Link
                          className={ui.secondary}
                          to={`/sets/${encodeId(item.set_id)}/workflows`}
                        >
                          Workflows
                        </Link>
                      )}
                      {contract.representative_update &&
                        item.status !== 'retired' && (
                          <Link
                            className={ui.secondary}
                            to={`/sets/${encodeId(item.set_id)}/representative`}
                          >
                            Choose representative
                          </Link>
                        )}

                      {showWorkManagement && (
                        <>
                          <Link
                            className={ui.secondary}
                            to={`/work?set_id=${encodeURIComponent(item.set_id)}`}
                          >
                            Work Queue
                          </Link>
                          <Link
                            className={ui.secondary}
                            to={`/sets/${encodeId(item.set_id)}/maintenance`}
                          >
                            Maintenance
                          </Link>
                        </>
                      )}
                    </div>
                    {contract.can_publish && (
                      <GroupPublication
                        key={item.set_id}
                        scope={`Resources in Set “${item.title}”`}
                        url={
                          setBase +
                          '/' +
                          encodeURIComponent(item.set_id) +
                          '/publication'
                        }
                        onChanged={() => setActivityRevision((v) => v + 1)}
                      />
                    )}
                    <p>
                      Set ID: <code>{item.set_id}</code> · Version{' '}
                      {item.lock_version}
                    </p>
                    <p className="text-sm text-text-secondary">
                      Source:{' '}
                      {item.source_deleted ? (
                        <span>{item.source_title} (deleted)</span>
                      ) : (
                        <Link to={`/sources/${encodeId(item.source_id)}`}>
                          {item.source_title}
                        </Link>
                      )}
                    </p>
                    <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
                      <div className="min-w-0">
                        <dl className="m-0 grid gap-x-5 gap-y-4 rounded-lg border border-border bg-surface p-4 sm:grid-cols-2 [&_dt]:mb-1 [&_dt]:text-xs [&_dt]:font-semibold [&_dt]:text-text-secondary [&_dd]:m-0 [&_dd]:text-sm">
                          {Object.entries({
                            Code: item.code,
                            Status: item.status,
                            ...(item.legacy_code
                              ? { 'Legacy code': item.legacy_code }
                              : {}),
                            'Set scope': item.set_scope,
                            'Endpoint URL': item.endpoint_url,
                            'Endpoint description': item.endpoint_description,
                            ...(item.workflow_catalog_id || !item.workflow
                              ? { Workflow: item.workflow_entry?.label }
                              : { 'Legacy workflow': item.workflow }),
                            'Review interval': item.review_interval,
                            'Harvest interval': item.harvest_interval,
                            Tags: item.tags?.join('\n'),
                            'Staff-only notes': item.admin_notes,
                          }).map(([label, value]) => (
                            <div key={label}>
                              <dt>{label}</dt>
                              <dd className="whitespace-pre-wrap [overflow-wrap:anywhere]">
                                {value || '—'}
                              </dd>
                            </div>
                          ))}
                          <SetDates item={item} />
                        </dl>
                        <p>
                          Workflow and interval labels describe intended work.
                          They do not start work or establish a schedule.
                        </p>
                      </div>
                      <div className="min-w-0">
                        {contract.activity_read ? (
                          <SetHistory key={item.set_id} id={item.set_id} />
                        ) : (
                          <p>Set history requires additional access.</p>
                        )}
                      </div>
                    </div>
                    {contract.activity_read &&
                      (item.status !== 'retired' ||
                        contract.states?.includes('retired')) && (
                        <SetActivityLog
                          key={item.set_id}
                          setId={item.set_id}
                          contract={contract}
                          changed={() =>
                            setActivityRevision((value) => value + 1)
                          }
                        />
                      )}
                  </>
                )
              }
            </Load>
          )
        }
      </Load>
    </main>
  );
}
const labels = {
  title: 'Title',
  code: 'Code',
  set_scope: 'Set scope',
  endpoint_url: 'Endpoint URL',
  endpoint_description: 'Endpoint description',
  workflow_catalog_id: 'Workflow',
  review_interval: 'Review interval',
  harvest_interval: 'Harvest interval',
  tags: 'Tags',
  admin_notes: 'Staff-only notes',
};
type Fields = Record<Exclude<keyof typeof labels, 'tags'>, string> & {
  tags: string[];
};
function displayValue(value: string | string[]) {
  return (Array.isArray(value) ? JSON.stringify(value) : value) || '(empty)';
}
function fields(item: SetRecord | null): Fields {
  return {
    title: item?.title ?? '',
    code: item?.code ?? '',
    set_scope: item?.set_scope ?? '',
    endpoint_url: item?.endpoint_url ?? '',
    endpoint_description: item?.endpoint_description ?? '',
    workflow_catalog_id: item?.workflow_catalog_id ?? '',
    review_interval: item?.review_interval ?? '',
    harvest_interval: item?.harvest_interval ?? '',
    tags: item?.tags ?? [],
    admin_notes: item?.admin_notes ?? '',
  };
}
function SetForm({
  initial,
  contract,
}: {
  initial: SetRecord | null;
  contract: SetContract;
}) {
  const [item, setItem] = useState(initial);
  const [draft, setDraft] = useState(() => fields(initial));
  const [params] = useSearchParams();
  const [source, setSource] = useState<string | null>(
    initial?.source_id ?? params.get('source_id')
  );
  const [error, setError] = useState<ApiError | null>(null);
  const [latest, setLatest] = useState<SetRecord | null>(null);
  const [conflicted, setConflicted] = useState(false);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState('');
  const summary = useRef<HTMLDivElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const receipt = useRef<{ body: string; key: string } | null>(null);
  const allow = useRef(false);
  const navigate = useNavigate();
  const savedFields = fields(item);
  const changed = (Object.keys(labels) as (keyof Fields)[]).filter(
    (name) => JSON.stringify(draft[name]) !== JSON.stringify(savedFields[name])
  );
  const sourceChanged = source !== (item?.source_id ?? null);
  const dirty = changed.length > 0 || sourceChanged;
  const blocker = useBlocker(() => (dirty || busy) && !allow.current);
  useBeforeUnload((event) => {
    if (dirty || busy) {
      event.preventDefault();
      event.returnValue = '';
    }
  });
  useEffect(() => {
    heading.current?.focus();
  }, []);
  useEffect(() => {
    if (error) summary.current?.focus();
  }, [error]);
  useEffect(() => {
    if (!dirty && !busy && blocker.state === 'blocked') blocker.proceed();
  }, [dirty, busy, blocker]);
  const canEdit = item
    ? contract.update && item.status !== 'retired'
    : contract.create;
  async function save(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setSaved('');
    const values = {
      ...draft,
      endpoint_url: draft.endpoint_url || null,
      workflow_catalog_id: draft.workflow_catalog_id || null,
    };
    const body = JSON.stringify(
      item
        ? {
            ...Object.fromEntries(changed.map((name) => [name, values[name]])),
            ...(sourceChanged ? { source_id: source } : {}),
            lock_version: item.lock_version,
          }
        : { ...values, source_id: source }
    );
    if (receipt.current?.body !== body)
      receipt.current = { body, key: crypto.randomUUID() };
    try {
      const result = await request<SetRecord>(
        item ? `${setBase}/${encodeURIComponent(item.set_id)}` : setBase,
        {
          method: item ? 'PATCH' : 'POST',
          body,
          headers: {
            'Content-Type': 'application/json',
            'X-GEOMG-Request': '1',
            'Idempotency-Key': receipt.current.key,
          },
        }
      );
      receipt.current = null;
      setItem(result);
      setSource(result.source_id);
      setDraft(fields(result));
      setLatest(null);
      setConflicted(false);
      setSaved('Set saved.');
      if (!item) {
        allow.current = true;
        navigate(`/sets/${encodeId(result.set_id)}?${params}`, {
          replace: true,
        });
      }
    } catch (failure) {
      if (failure instanceof ApiError && failure.code === 'stale_version')
        setConflicted(true);
      setError(
        failure instanceof ApiError
          ? failure
          : new ApiError('Save failed. Your draft is preserved.')
      );
    } finally {
      setBusy(false);
    }
  }
  async function compare() {
    setBusy(true);
    try {
      setLatest(
        await request<SetRecord>(
          `${setBase}/${encodeURIComponent(item!.set_id)}`
        )
      );
    } catch (failure) {
      setError(failure as ApiError);
    } finally {
      setBusy(false);
    }
  }
  function adopt(keep: boolean) {
    const next = fields(latest!);
    if (keep)
      for (const name of changed) Object.assign(next, { [name]: draft[name] });
    setDraft(next);
    if (!keep || !sourceChanged) setSource(latest!.source_id);
    setItem(latest);
    setLatest(null);
    setConflicted(false);
    setError(null);
    receipt.current = null;
  }
  return (
    <>
      <h1 ref={heading} tabIndex={-1}>
        {item ? 'Edit Set' : 'Create Set'}
      </h1>
      {item && (
        <>
          <p className="text-sm text-text-secondary">
            Set ID: <code>{item.set_id}</code> · Version {item.lock_version}
          </p>
          <dl className="mb-4 flex flex-wrap gap-x-6 gap-y-2 text-sm [&_dt]:font-semibold [&_dd]:m-0">
            <SetDates item={item} />
          </dl>
        </>
      )}
      {!canEdit && (
        <p role="alert">
          {item?.status === 'retired'
            ? 'Restore this Set before editing.'
            : `You do not have permission to ${item ? 'edit' : 'create'} Sets.`}
        </p>
      )}
      {error && (
        <div role="alert" className={ui.error} ref={summary} tabIndex={-1}>
          <h2>Changes need attention</h2>
          <p>{error.message}</p>
          {error.fields.length > 0 && (
            <ul>
              {error.fields.map((field, index) => (
                <li key={index}>
                  <a href={`#set-${field.field}`}>
                    {field.field}: {field.message}
                  </a>
                </li>
              ))}
            </ul>
          )}
          {conflicted && (
            <ActionButton
              disabled={busy}
              className={ui.secondary}
              onClick={compare}
            >
              Load latest for comparison
            </ActionButton>
          )}
        </div>
      )}
      {latest && (
        <section className={ui.notice} aria-label="Set conflict comparison">
          <h2>Review saved version {latest.lock_version}</h2>
          <dl className={ui.definitionList}>
            {sourceChanged && (
              <div>
                <dt>Source</dt>
                <dd>
                  Saved {latest.source_id}, selected {source}
                </dd>
              </div>
            )}
            {changed.map((name) => (
              <div key={name}>
                <dt>{labels[name]}</dt>
                <dd>
                  Saved: {displayValue(fields(latest)[name])}
                  <br />
                  Your draft: {displayValue(draft[name])}
                </dd>
              </div>
            ))}
          </dl>
          <ActionButton className={ui.secondary} onClick={() => adopt(true)}>
            Keep my changes on latest version
          </ActionButton>
          <ActionButton className={ui.secondary} onClick={() => adopt(false)}>
            Discard my changes and use latest
          </ActionButton>
        </section>
      )}
      <div
        className={
          item
            ? 'grid items-start gap-5 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]'
            : ''
        }
      >
        <form
          className={`${ui.form} !mt-0 max-w-5xl [&_input]:h-10 [&_select]:h-10 [&_textarea]:h-24 [&_textarea]:min-h-24 [&_label]:leading-5 [&_small]:text-xs`}
          onSubmit={save}
          noValidate
        >
          <fieldset
            disabled={!canEdit || busy}
            className="grid grid-cols-1 items-start gap-x-5 gap-y-4 md:grid-cols-2"
          >
            <legend className="sr-only">Set fields</legend>
            {item && !contract.change_source ? (
              <p className="m-0 md:col-span-2">
                Source:{' '}
                {item.source_deleted ? (
                  <span>{item.source_title} (deleted)</span>
                ) : (
                  <Link to={`/sources/${encodeId(item.source_id)}`}>
                    {item.source_title}
                  </Link>
                )}
              </p>
            ) : (
              <div id="set-source_id" tabIndex={-1} className="md:col-span-2">
                <p>
                  A Source is required.{' '}
                  {item && <span>Current Source {item.source_title}</span>}
                </p>
                <SourcePicker
                  value={source}
                  saved={item?.source_id ?? null}
                  required
                  canRead={true}
                  canUse={canEdit}
                  change={setSource}
                />
              </div>
            )}
            {item?.legacy_code && <p>Legacy code: {item.legacy_code}</p>}
            {!item && <p>Status: Active</p>}
            {(Object.keys(labels) as (keyof Fields)[]).map((name) => (
              <div
                className={`${ui.field} gap-1 ${['tags', 'endpoint_description', 'admin_notes', 'set_scope', 'endpoint_url'].includes(name) ? 'md:col-span-2' : ''}`}
                key={name}
              >
                {name !== 'tags' && (
                  <label htmlFor={`set-${name}`}>
                    {labels[name]}
                    {name === 'title' && ' (required)'}
                  </label>
                )}
                {name === 'workflow_catalog_id' ? (
                  <WorkflowCatalogSelect
                    id={`set-${name}`}
                    value={draft[name]}
                    legacy={item?.workflow}
                    onChange={(value) => {
                      setDraft({ ...draft, [name]: value ?? '' });
                      setSaved('');
                    }}
                  />
                ) : name === 'tags' ? (
                  <fieldset
                    id="set-tags"
                    tabIndex={-1}
                    aria-describedby={
                      contract.fields.tags?.description
                        ? 'set-tags-help'
                        : undefined
                    }
                  >
                    <legend>Tags</legend>
                    {draft.tags.map((tag, index) => (
                      <div className={ui.inline} key={index}>
                        <label htmlFor={`set-tags.${index}`}>
                          Tag {index + 1}
                        </label>
                        <TextArea
                          id={`set-tags.${index}`}
                          maxLength={contract.fields.tags?.items?.maxLength}
                          aria-invalid={
                            error?.fields.some(
                              (field) => field.field === `tags.${index}`
                            ) || undefined
                          }
                          className="!h-10 !min-h-10"
                          value={tag}
                          rows={1}
                          onChange={(event) => {
                            setDraft({
                              ...draft,
                              tags: draft.tags.map((value, i) =>
                                i === index ? event.target.value : value
                              ),
                            });
                            setSaved('');
                          }}
                        />
                        <ActionButton
                          type="button"
                          className={ui.secondary}
                          aria-label={`Remove tag ${index + 1}`}
                          onClick={() => {
                            setDraft({
                              ...draft,
                              tags: draft.tags.filter((_, i) => i !== index),
                            });
                            setSaved('');
                          }}
                        >
                          Remove
                        </ActionButton>
                      </div>
                    ))}
                    <ActionButton
                      type="button"
                      className={ui.secondary}
                      disabled={
                        draft.tags.length >=
                        (contract.fields.tags?.maxItems ?? 50)
                      }
                      onClick={() => {
                        setDraft({ ...draft, tags: [...draft.tags, ''] });
                        setSaved('');
                      }}
                    >
                      Add tag
                    </ActionButton>
                  </fieldset>
                ) : name === 'endpoint_description' ||
                  name === 'admin_notes' ||
                  name === 'set_scope' ? (
                  <TextArea
                    id={`set-${name}`}
                    aria-describedby={
                      contract.fields[name]?.description
                        ? `set-${name}-help`
                        : undefined
                    }
                    value={draft[name]}
                    maxLength={contract.fields[name]?.maxLength}
                    rows={name === 'admin_notes' ? 8 : 5}
                    aria-invalid={
                      error?.fields.some((field) => field.field === name) ||
                      undefined
                    }
                    onChange={(event) => {
                      setDraft({ ...draft, [name]: event.target.value });
                      setSaved('');
                    }}
                  />
                ) : (
                  <TextInput
                    id={`set-${name}`}
                    aria-describedby={
                      contract.fields[name]?.description
                        ? `set-${name}-help`
                        : undefined
                    }
                    value={draft[name]}
                    type={name === 'endpoint_url' ? 'url' : 'text'}
                    required={name === 'title'}
                    maxLength={contract.fields[name]?.maxLength}
                    aria-invalid={
                      error?.fields.some((field) => field.field === name) ||
                      undefined
                    }
                    onChange={(event) => {
                      setDraft({ ...draft, [name]: event.target.value });
                      setSaved('');
                    }}
                  />
                )}
                {contract.fields[name]?.description && (
                  <small id={`set-${name}-help`}>
                    {contract.fields[name].description}
                  </small>
                )}
              </div>
            ))}
          </fieldset>
          <div className={ui.actions}>
            <ActionButton
              className={ui.primary}
              disabled={!canEdit || busy || (!!item && (!dirty || !source))}
            >
              {busy ? 'Saving…' : 'Save Set'}
            </ActionButton>
            {item && (
              <Link
                className={ui.secondary}
                to={`/sets/${encodeId(item.set_id)}?${params}`}
              >
                View Set
              </Link>
            )}
          </div>
          {saved && <p role="status">{saved}</p>}
        </form>
        {item && contract.activity_read && (
          <div className="min-w-0">
            <SetHistory key={item.lock_version} id={item.set_id} />
          </div>
        )}
      </div>
      {blocker.state === 'blocked' && (
        <DiscardDialog
          busy={busy}
          keep={() => blocker.reset()}
          discard={() => blocker.proceed()}
        />
      )}
    </>
  );
}
