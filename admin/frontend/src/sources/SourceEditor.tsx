import { GroupPublication } from '../resources/GroupPublication';
import { CatalogDeletion } from '../ui/CatalogDeletion';
import { encodeId, decodeId } from '../urlIds';
import { DetailTabs } from '../ui/DetailTabs';
import { ui } from '../ui/styles';
import {
  TextInput,
  TextArea,
  SelectControl,
  ActionButton,
} from '../ui/controls';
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
  sourceBase,
  type Source,
  type SourceContract,
} from './api';
import { Load, SourceHistory, SourceResources } from './SourceBrowse';

export function SourcePage({
  mode = 'detail',
}: {
  mode?: 'detail' | 'edit' | 'create';
}) {
  const { sourceId: routeKey } = useParams();
  const [publicationRevision, setPublicationRevision] = useState(0);
  const sourceId = decodeId(routeKey ?? '');
  const [params] = useSearchParams();
  return (
    <main id="main-content" className={ui.page}>
      <Link className={ui.backLink} to={`/sources?${params}`}>
        Back to Sources
      </Link>
      <Load<SourceContract>
        key={`${mode}:${sourceId}`}
        url={'/api/v1/admin/contracts/sources'}
      >
        {(contract) =>
          mode === 'create' ? (
            <SourceForm initial={null} contract={contract} />
          ) : (
            <Load<Source>
              url={`${sourceBase}/${encodeURIComponent(sourceId!)}`}
            >
              {(item) =>
                mode === 'edit' ? (
                  <SourceForm
                    key={item.source_id}
                    initial={item}
                    contract={contract}
                  />
                ) : (
                  <>
                    <header className="mb-4 flex flex-wrap items-center justify-between gap-4">
                      <div className="min-w-0 flex-1 basis-80">
                        <p className={ui.kicker}>Source</p>
                        <h1 className="[overflow-wrap:anywhere]">
                          {item.title}
                        </h1>
                        <p className="text-sm text-text-secondary">
                          Source ID: <code>{item.source_id}</code>
                          {item.legacy_code && (
                            <>
                              {' '}
                              · Legacy code: <code>{item.legacy_code}</code>
                            </>
                          )}{' '}
                          · Version {item.lock_version}
                        </p>
                      </div>
                      <div className="flex flex-wrap gap-3">
                        {contract.can_delete && (
                          <CatalogDeletion
                            kind="sources"
                            ids={[item.source_id]}
                            title={item.title}
                          />
                        )}
                        {item.landing_page && (
                          <a
                            className={ui.secondary}
                            href={item.landing_page}
                            target="_blank"
                            rel="noreferrer"
                          >
                            Visit website{' '}
                            <span className="sr-only">
                              (opens in a new tab)
                            </span>
                            ↗
                          </a>
                        )}
                        {contract.update && (
                          <Link
                            className={ui.primary}
                            to={`/sources/${encodeId(item.source_id)}/edit?${params}`}
                          >
                            Edit Source
                          </Link>
                        )}
                      </div>
                    </header>
                    {contract.can_publish && (
                      <GroupPublication
                        key={item.source_id}
                        scope={`Accessible Resources in Source “${item.title}”`}
                        url={
                          sourceBase +
                          '/' +
                          encodeURIComponent(item.source_id) +
                          '/publication'
                        }
                        onChanged={() => setPublicationRevision((v) => v + 1)}
                      />
                    )}
                    <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
                      <div className="min-w-0">
                        <section
                          className={`${ui.panel} mb-4`}
                          aria-label="Source overview"
                        >
                          <h2>About this Source</h2>
                          <p className="max-w-4xl whitespace-pre-wrap text-sm leading-6 text-text-secondary [overflow-wrap:anywhere]">
                            {item.description || 'No description.'}
                          </p>
                          {item.landing_page ? (
                            <a
                              className="text-sm text-active [overflow-wrap:anywhere] hover:underline"
                              href={item.landing_page}
                            >
                              {item.landing_page}
                            </a>
                          ) : (
                            <p>No landing page.</p>
                          )}
                          <dl className={ui.definitionList}>
                            {(
                              [
                                'code',
                                'organization',
                                'btaa_contributor',
                                'platform',
                                'status',
                                'content_type',
                                'geographic_scope',
                              ] as const
                            ).map((name) => {
                              const value = item[name];
                              return (
                                <div key={name}>
                                  <dt>{labels[name]}</dt>
                                  <dd className="whitespace-pre-line [overflow-wrap:anywhere]">
                                    {(Array.isArray(value)
                                      ? value.join('\n')
                                      : value) || '—'}
                                  </dd>
                                </div>
                              );
                            })}
                          </dl>
                          <p className="mt-4 mb-0 text-xs text-text-secondary">
                            Created{' '}
                            <time dateTime={item.created_at}>
                              {new Date(item.created_at).toLocaleString()}
                            </time>
                          </p>
                          <p className="mt-4 mb-0 text-xs text-text-secondary">
                            Last updated{' '}
                            <time dateTime={item.updated_at}>
                              {new Date(item.updated_at).toLocaleString()}
                            </time>
                          </p>
                        </section>
                        <details className={`${ui.panel} mb-4`}>
                          <summary className="cursor-pointer text-sm font-semibold">
                            Staff-only notes
                          </summary>
                          <p className="mt-4 mb-0 whitespace-pre-wrap text-sm leading-6 text-text-secondary [overflow-wrap:anywhere]">
                            {item.admin_notes || 'No staff notes.'}
                          </p>
                        </details>
                        {contract.set_read && (
                          <section
                            className={`${ui.panel} mb-4`}
                            aria-label="Source Sets"
                          >
                            <h2>Sets</h2>
                            <Link
                              className={ui.secondary}
                              to={`/sets?${new URLSearchParams({ source_id: item.source_id })}`}
                            >
                              Browse Sets for this Source
                            </Link>
                          </section>
                        )}
                      </div>
                      <DetailTabs
                        tabs={[
                          {
                            label: 'Activity Log',
                            content: contract.activity_read ? (
                              <SourceHistory
                                key={`history:${item.source_id}`}
                                id={item.source_id}
                              />
                            ) : (
                              <p>Source history requires additional access.</p>
                            ),
                          },
                          {
                            label: 'Browse Resources',
                            content: contract.resource_read ? (
                              <SourceResources
                                key={`resources:${item.source_id}:${publicationRevision}`}
                                id={item.source_id}
                              />
                            ) : (
                              <p>
                                Resource browsing requires additional access.
                              </p>
                            ),
                          },
                        ]}
                      />
                    </div>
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
  organization: 'Organization',
  btaa_contributor: 'BTAA contributor',
  platform: 'Platform',
  status: 'Status',
  content_type: 'Content type',
  geographic_scope: 'Geographic scope',
  legacy_code: 'Legacy code',
  description: 'Description',
  landing_page: 'Landing page',
  admin_notes: 'Staff-only notes',
};
type Fields = Record<keyof typeof labels, string>;
function fields(item: Source | null, contract: SourceContract): Fields {
  return {
    title: item?.title ?? '',
    code: item?.code ?? '',
    organization: item?.organization ?? '',
    btaa_contributor: item?.btaa_contributor ?? '',
    platform: item?.platform ?? '',
    status: item?.status ?? contract.fields.status.default ?? '',
    content_type: item?.content_type.join('\n') ?? '',
    geographic_scope: item?.geographic_scope.join('\n') ?? '',
    legacy_code: item?.legacy_code ?? '',
    description: item?.description ?? '',
    landing_page: item?.landing_page ?? '',
    admin_notes: item?.admin_notes ?? '',
  };
}
function SourceForm({
  initial,
  contract,
}: {
  initial: Source | null;
  contract: SourceContract;
}) {
  const [item, setItem] = useState(initial);
  const [draft, setDraft] = useState(() => fields(initial, contract));
  const [error, setError] = useState<ApiError | null>(null);
  const [latest, setLatest] = useState<Source | null>(null);
  const [conflicted, setConflicted] = useState(false);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState('');
  const summary = useRef<HTMLDivElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const receipt = useRef<{ body: string; key: string } | null>(null);
  const allow = useRef(false);
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const original = fields(item, contract);
  const changed = (Object.keys(labels) as (keyof Fields)[]).filter(
    (name) => draft[name] !== original[name]
  );
  const dirty = changed.length > 0;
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
  const canEdit = item ? contract.update : contract.create;
  async function save(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setSaved('');
    const values = {
      ...draft,
      code: draft.code || null,
      organization: draft.organization || null,
      platform: draft.platform || null,
      btaa_contributor: draft.btaa_contributor || null,
      content_type: draft.content_type
        .split('\n')
        .map((value) => value.trim())
        .filter(Boolean),
      geographic_scope: draft.geographic_scope
        .split('\n')
        .map((value) => value.trim())
        .filter(Boolean),
      landing_page: draft.landing_page || null,
      legacy_code: draft.legacy_code || null,
    };
    const body = JSON.stringify(
      item
        ? {
            ...Object.fromEntries(changed.map((name) => [name, values[name]])),
            lock_version: item.lock_version,
          }
        : values
    );
    if (receipt.current?.body !== body)
      receipt.current = { body, key: crypto.randomUUID() };
    try {
      const result = await request<Source>(
        item
          ? `${sourceBase}/${encodeURIComponent(item.source_id)}`
          : sourceBase,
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
      setDraft(fields(result, contract));
      setLatest(null);
      setConflicted(false);
      setSaved('Source saved.');
      if (!item) {
        allow.current = true;
        navigate(`/sources/${encodeId(result.source_id)}?${params}`, {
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
        await request<Source>(
          `${sourceBase}/${encodeURIComponent(item!.source_id)}`
        )
      );
    } catch (failure) {
      setError(failure as ApiError);
    } finally {
      setBusy(false);
    }
  }
  function adopt(keep: boolean) {
    const next = fields(latest!, contract);
    if (keep) for (const name of changed) next[name] = draft[name];
    setDraft(next);
    setItem(latest);
    setLatest(null);
    setConflicted(false);
    setError(null);
    receipt.current = null;
  }
  return (
    <>
      <h1 ref={heading} tabIndex={-1}>
        {item ? 'Edit Source' : 'Create Source'}
      </h1>
      {item && (
        <p className="text-sm text-text-secondary">
          Source ID: <code>{item.source_id}</code> · Version {item.lock_version}
        </p>
      )}
      {!canEdit && (
        <p role="alert">
          You do not have permission to {item ? 'edit' : 'create'} Sources.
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
                  <a href={`#source-${field.field.split('.')[0]}`}>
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
        <section className={ui.notice} aria-label="Source conflict comparison">
          <h2>Review saved version {latest.lock_version}</h2>
          <dl className={ui.definitionList}>
            {changed.map((name) => (
              <div key={name}>
                <dt>{labels[name]}</dt>
                <dd>
                  Saved: {fields(latest, contract)[name] || '(empty)'}
                  <br />
                  Your draft: {draft[name] || '(empty)'}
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
            <legend className="sr-only">Source fields</legend>
            {(Object.keys(labels) as (keyof Fields)[]).map((name) => {
              const field = contract.fields[name];
              const multiple =
                name === 'content_type' || name === 'geographic_scope';
              const multiline =
                multiple || name === 'description' || name === 'admin_notes';
              const required = name === 'title' || name === 'status';
              const props = {
                id: `source-${name}`,
                value: draft[name],
                required,
                'aria-invalid':
                  error?.fields.some(
                    (issue) => issue.field.split('.')[0] === name
                  ) || undefined,
                onChange: (
                  event: React.ChangeEvent<
                    HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement
                  >
                ) => {
                  setDraft({ ...draft, [name]: event.target.value });
                  setSaved('');
                },
              };
              return (
                <div
                  className={`${ui.field} gap-1 ${multiline || name === 'landing_page' ? 'md:col-span-2' : ''}`}
                  key={name}
                >
                  <label htmlFor={props.id}>
                    {labels[name]}
                    {required && ' (required)'}
                  </label>
                  {name === 'status' || name === 'btaa_contributor' ? (
                    <SelectControl {...props}>
                      {!required && (
                        <option value="">Select a contributor</option>
                      )}
                      {(
                        field.enum ??
                        field.anyOf?.find((option) => option.enum)?.enum
                      )?.map((value) => (
                        <option key={value} value={value}>
                          {value}
                        </option>
                      ))}
                    </SelectControl>
                  ) : multiline ? (
                    <TextArea
                      {...props}
                      maxLength={field.maxLength}
                      rows={name === 'admin_notes' ? 8 : 5}
                      aria-describedby={
                        multiple ? `${props.id}-hint` : undefined
                      }
                    />
                  ) : (
                    <TextInput
                      {...props}
                      type={name === 'landing_page' ? 'url' : 'text'}
                      maxLength={field.maxLength}
                    />
                  )}
                  {multiple && (
                    <small id={`${props.id}-hint`}>
                      {name === 'content_type'
                        ? 'Enter one value per line, such as Maps, Data, or Imagery.'
                        : 'Enter one value per line.'}
                    </small>
                  )}
                </div>
              );
            })}
          </fieldset>
          <div className={ui.actions}>
            <ActionButton
              className={ui.primary}
              disabled={!canEdit || busy || (!!item && !dirty)}
            >
              {busy ? 'Saving…' : 'Save Source'}
            </ActionButton>
            {item && (
              <Link
                className={ui.secondary}
                to={`/sources/${encodeId(item.source_id)}?${params}`}
              >
                View Source
              </Link>
            )}
          </div>
          {saved && <p role="status">{saved}</p>}
        </form>
        {item && contract.activity_read && (
          <div className="min-w-0">
            <SourceHistory key={item.lock_version} id={item.source_id} />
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
