import { AccessLinks, type AccessLink } from './AccessLinks';
import { DistributionExport } from './DistributionExport';
import { resourceApiPath } from '../urlIds';
import { ui } from '../ui/styles';
import {
  TextInput,
  TextArea,
  SelectControl,
  ActionButton,
} from '../ui/controls';
import { Fragment, useEffect, useRef, useState } from 'react';
import { Link, useBeforeUnload, useBlocker } from 'react-router';
import { ApiError, request } from '../sets/api';
import { DiscardDialog } from '../ui/DiscardDialog';
import { type Resource } from './ResourcePages';
import { ResourcePublication } from './ResourcePublication';
import { usePublicationChange, type PublicationAction } from './publication';
import { ResourceRelationships } from './ResourceRelationships';
import { ResourceSetField } from './ResourceSetField';

export type Distribution = {
  distribution_type_id: number;
  url: string;
  label: string | null;
};
export type ResourceDetailData = Resource & {
  editable?: boolean;
  export_warnings?: string[];
  quality_warnings?: string[];
  projection_status?: 'pending' | 'live' | 'unlisted' | null;
  distributions?: Distribution[];
  source_record: Record<string, unknown> | null;
  import_warnings: string[];
};
export type Field = {
  name: string;
  label: string;
  section: string;
  kind: string;
  required: boolean;
  choices: string[];
  control?: string;
  suggestions?: string[];
  multiline: boolean;
};
type Contract = {
  fields: Field[];
  sections: string[];
  distribution_types: { id: number; distribution_type: string }[];
  can_update: boolean;
  maximum_values: number;
};

export function ResourceEditor({
  item,
  onSaved,
}: {
  item: ResourceDetailData;
  onSaved: (value: ResourceDetailData) => void;
}) {
  const [contract, setContract] = useState<Contract | null>(null);
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let active = true;
    request<Contract>('/api/v1/admin/contracts/resources')
      .then((value) => {
        if (!Array.isArray(value.fields))
          throw new Error('Invalid editor contract');
        if (active) setContract(value);
      })
      .catch(() => {
        if (active) setFailed(true);
      });
    return () => {
      active = false;
    };
  }, [retry]);
  if (failed)
    return (
      <div role="alert" className={ui.notice}>
        <p>The editor could not be loaded.</p>
        <ActionButton
          className={ui.secondary}
          onClick={() => {
            setFailed(false);
            setRetry(retry + 1);
          }}
        >
          Retry editor
        </ActionButton>
      </div>
    );
  if (!contract) return <p role="status">Loading editor…</p>;
  return <EditorForm item={item} contract={contract} onSaved={onSaved} />;
}

function EditorForm({
  item,
  contract,
  onSaved,
}: {
  item: ResourceDetailData;
  contract: Contract;
  onSaved: (value: ResourceDetailData) => void;
}) {
  const sections = contract.sections;
  const [section, setSection] = useState(
    sections.includes('Description') ? 'Description' : sections[0]
  );
  const [values, setValues] = useState<Record<string, unknown>>({});
  const [clears, setClears] = useState<string[]>([]);
  const [access, setAccess] = useState<AccessLink[] | null>(null);
  const [links, setLinks] = useState<Distribution[] | null>(null);
  const [operation, setOperation] = useState<
    'metadata' | 'publication' | 'reload' | 'set' | null
  >(null);
  const busy = operation !== null;
  const [error, setError] = useState<ApiError | null>(null);
  const [saved, setSaved] = useState<'metadata' | 'publication' | null>(null);
  const [latest, setLatest] = useState<ResourceDetailData | null>(null);
  const [base, setBase] = useState(item);
  const [preview, setPreview] = useState<{
    body: string;
    preview_id: string;
    changes: Record<string, { before: unknown; after: unknown }>;
  } | null>(null);
  const published = base.publication_state === 'published';
  useEffect(() => {
    if (base.projection_status !== 'pending') return;
    let active = true;
    const timer = window.setInterval(async () => {
      try {
        const current = await request<ResourceDetailData>(
          resourceApiPath(item.id)
        );
        if (
          active &&
          current.lock_version === base.lock_version &&
          (current.projection_status === 'live' ||
            current.projection_status === 'unlisted')
        ) {
          setBase(current);
        }
      } catch {
        /* Retain the saved status and retry the read. */
      }
    }, 3000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [base.lock_version, base.projection_status, item.id]);
  const receipt = useRef<{ body: string; key: string } | null>(null);
  const summary = useRef<HTMLDivElement>(null);
  const dirty =
    Object.keys(values).length > 0 ||
    clears.length > 0 ||
    access !== null ||
    links !== null;
  const editable = contract.can_update && !!base.editable;
  const blocker = useBlocker(dirty || busy);
  useBeforeUnload((event) => {
    if (dirty || busy) {
      event.preventDefault();
      event.returnValue = '';
    }
  });
  const errorField = useRef<string | undefined>(undefined);
  // Focus only after React has mounted the section and re-enabled its controls.
  useEffect(() => {
    if (!error || busy) return;
    const target = errorField.current;
    errorField.current = undefined;
    const input = target && document.getElementById('resource-field-' + target);
    if (input) input.focus();
    else summary.current?.focus();
  }, [error, busy]);
  function showError(failure: ApiError) {
    const field = contract.fields.find(
      (f) =>
        failure.message.includes(f.name + ':') ||
        failure.message.includes(f.label + ':') ||
        (failure.code === 'publication_incomplete' &&
          failure.message.includes(f.label))
    );
    // Published confirmations wrap the same fields in "edit". The URL
    // validator on a Distribution can report the entire row as invalid.
    const linkField = failure.fields
      .map((issue) => issue.field.replace(/^edit\./, ''))
      .find((path) => /^(distributions|access_links)(\.|$)/.test(path))
      ?.replace(/^(distributions\.\d+)$/, '$1.url');
    errorField.current = field?.name ?? linkField;
    if (field) setSection(field.section);
    else if (
      linkField ||
      failure.code === 'invalid_distributions' ||
      failure.message.includes('Access Link') ||
      failure.fields.some((issue) => issue.message.includes('Access Link'))
    )
      setSection('Distributions');
    setError(failure);
  }
  useEffect(() => {
    if (!dirty && !busy && blocker.state === 'blocked') blocker.proceed();
  }, [dirty, busy, blocker]);
  function change(name: string, value: unknown) {
    setPreview(null);
    setSaved(null);
    setClears((old) => old.filter((field) => field !== name));
    setValues((old) => {
      const next = { ...old };
      if (JSON.stringify(value) === JSON.stringify(base.metadata[name] ?? ''))
        delete next[name];
      else next[name] = value;
      return next;
    });
  }
  function clear(name: string) {
    setPreview(null);
    setSaved(null);
    setValues((old) => {
      const next = { ...old };
      delete next[name];
      return next;
    });
    setClears((old) =>
      old.includes(name)
        ? old.filter((field) => field !== name)
        : [...old, name]
    );
  }
  function changeLinks(next: Distribution[]) {
    setPreview(null);
    setSaved(null);
    setLinks(
      JSON.stringify(next) === JSON.stringify(base.distributions ?? [])
        ? null
        : next
    );
  }
  function saveStatus() {
    if (operation === 'reload') return 'Loading latest version…';
    if (operation === 'set') return 'Saving Set…';
    if (busy) return 'Saving…';
    if (dirty) return 'Unsaved changes';
    if (saved === 'publication')
      return base.publication_state === 'draft'
        ? 'Resource moved to draft.'
        : published
          ? 'Resource published.'
          : 'Resource unpublished.';
    if (saved === 'metadata') {
      if (!published) return 'Changes saved.';
      return base.projection_status === 'live'
        ? 'Live on dev2'
        : 'Saved · updating dev2';
    }
    return 'No unsaved changes';
  }
  function mutationHeaders(body: string) {
    if (receipt.current?.body !== body)
      receipt.current = { body, key: crypto.randomUUID() };
    return {
      'Content-Type': 'application/json',
      'X-GEOMG-Request': '1',
      'Idempotency-Key': receipt.current.key,
    };
  }
  const savePublication = usePublicationChange();
  async function changePublication(target: PublicationAction) {
    const allowed =
      target === 'restore'
        ? base.can_restore
        : base.publication_targets?.includes(target);
    if (!allowed || dirty || busy || latest) return;
    setOperation('publication');
    setError(null);
    setSaved(null);
    try {
      const result = await savePublication(base, target);
      setBase(result);
      onSaved(result);
      setPreview(null);
      setSaved('publication');
    } catch (caught) {
      showError(
        caught instanceof ApiError
          ? caught
          : new ApiError('Could not change publication.')
      );
    } finally {
      setOperation(null);
    }
  }
  async function save(event: React.FormEvent) {
    event.preventDefault();
    if (!editable || busy || latest) return;
    setOperation('metadata');
    setError(null);
    setSaved(null);
    const body = JSON.stringify({
      ...(published ? { lock_version: base.lock_version } : {}),
      values,
      clear_fields: clears,
      ...(access !== null ? { access_links: access } : {}),
      ...(links !== null ? { distributions: links } : {}),
    });
    try {
      const path = resourceApiPath(item.id);
      if (published && preview?.body !== body) {
        const result = await request<{
          preview_id: string;
          changes: Record<string, { before: unknown; after: unknown }>;
        }>(path + '/published-edits/preview', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-GEOMG-Request': '1',
          },
          body,
        });
        setPreview({ ...result, body });
        return;
      }
      const result = await request<ResourceDetailData>(
        published ? path + '/published-edits' : path,
        {
          method: published ? 'POST' : 'PATCH',
          headers: mutationHeaders(body),
          body: published
            ? JSON.stringify({
                confirmed: true,
                preview_id: preview?.preview_id,
                edit: JSON.parse(body),
              })
            : body,
        }
      );
      receipt.current = null;
      setBase(result);
      onSaved(result);
      setValues({});
      setClears([]);
      setLinks(null);
      setAccess(null);
      setLatest(null);
      setPreview(null);
      setSaved('metadata');
    } catch (caught) {
      showError(
        caught instanceof ApiError
          ? caught
          : new ApiError('Could not save. Your draft is preserved.')
      );
    } finally {
      setOperation(null);
    }
  }
  async function loadLatest() {
    setOperation('reload');
    try {
      const current = await request<ResourceDetailData>(
        resourceApiPath(item.id)
      );
      if (dirty) setLatest(current);
      else {
        setBase(current);
        onSaved(current);
        setError(null);
        setPreview(null);
        receipt.current = null;
      }
    } catch {
      setError(
        new ApiError(
          'Latest version could not be loaded. Your draft is preserved.'
        )
      );
    } finally {
      setOperation(null);
    }
  }
  function adoptLatest(keepDraft: boolean) {
    if (!latest) return;
    setBase(latest);
    onSaved(latest);
    setPreview(null);
    if (!keepDraft) {
      setValues({});
      setClears([]);
      setLinks(null);
      setAccess(null);
    }
    setLatest(null);
    setError(null);
    receipt.current = null;
  }
  return (
    <section
      className="my-6 min-w-0 rounded-lg border border-border bg-surface shadow-xs"
      aria-label="Compact Resource editor"
    >
      <ResourcePublication
        item={base}
        dirty={dirty}
        saving={operation === 'publication'}
        disabled={busy || !!latest || error?.code === 'stale_version'}
        change={changePublication}
      />
      {!editable && <p className={ui.notice}>Read-only metadata.</p>}
      {error && (
        <div className={ui.error} role="alert" ref={summary} tabIndex={-1}>
          <h2>Changes need attention</h2>
          <p>
            {error.fields.length
              ? 'Review these validation errors. Your changes have not been saved.'
              : error.message}
          </p>
          {!!error.fields.length && (
            <ul>
              {error.fields.map((issue, index) => (
                <li key={index}>
                  {issue.field}: {issue.message}
                </li>
              ))}
            </ul>
          )}
          {error.code === 'stale_version' && (
            <ActionButton
              className={ui.secondary}
              disabled={busy}
              onClick={loadLatest}
            >
              {dirty ? 'Load latest for comparison' : 'Load latest version'}
            </ActionButton>
          )}
        </div>
      )}
      {latest && (
        <div className={ui.notice}>
          <h2>Review latest saved changes</h2>
          <p>
            Your unsaved fields remain in the form. Compare each changed field
            before applying them to this version.
          </p>
          <dl className={ui.comparison}>
            {[...new Set([...Object.keys(values), ...clears])].map((name) => (
              <div key={name}>
                <dt>
                  {contract.fields.find((field) => field.name === name)
                    ?.label ?? name}
                </dt>
                <dd>
                  Saved: {JSON.stringify(latest.metadata[name] ?? null)}
                  <br />
                  Your draft:{' '}
                  {clears.includes(name)
                    ? 'Explicit clear'
                    : JSON.stringify(values[name])}
                </dd>
              </div>
            ))}
          </dl>
          {links !== null && (
            <>
              <h3>Saved Distributions</h3>
              <pre className="max-w-xl whitespace-pre-wrap text-xs [overflow-wrap:anywhere]">
                {JSON.stringify(latest.distributions, null, 2)}
              </pre>
              <h3>Your Distributions</h3>
              <pre className="max-w-xl whitespace-pre-wrap text-xs [overflow-wrap:anywhere]">
                {JSON.stringify(links, null, 2)}
              </pre>
            </>
          )}
          <div className={ui.actions}>
            <ActionButton
              className={ui.secondary}
              onClick={() => adoptLatest(true)}
            >
              Keep my changes on latest version
            </ActionButton>
            <ActionButton
              className={ui.secondary}
              onClick={() => adoptLatest(false)}
            >
              Discard my changes and use latest
            </ActionButton>
          </div>
        </div>
      )}
      <form
        onSubmit={save}
        noValidate
        className="md:grid md:grid-cols-[14rem_minmax(0,1fr)]"
      >
        <div className="col-span-full">
          <ResourceSetField
            item={base}
            disabled={busy || !!latest}
            onSavingChange={(saving) => setOperation(saving ? 'set' : null)}
            onChanged={(current, committed) => {
              setPreview(null);
              setError(null);
              setSaved(null);
              receipt.current = null;
              if (dirty && current.lock_version !== committed) {
                // Someone saved after the Set change. Compare before adopting
                // their version so unsaved edits cannot silently overwrite it.
                setLatest(current);
                return;
              }
              // Unsaved metadata stays in the form and applies to the new version.
              setBase(current);
              onSaved(current);
            }}
          />
        </div>
        <MetadataSections
          sections={sections}
          section={section}
          select={setSection}
        />
        <div
          role="tabpanel"
          className="min-w-0"
          id={`resource-panel-${sections.indexOf(section)}`}
          aria-labelledby={`resource-tab-${sections.indexOf(section)}`}
          tabIndex={0}
        >
          <Link
            className={ui.textAction + ' mx-2 mt-2'}
            to={'/schema?' + new URLSearchParams({ section })}
            target="_blank"
            rel="noopener"
          >
            {section} field guide
            <span aria-hidden="true" className="ml-1">
              ↗
            </span>
            <span className="sr-only"> (opens in a new tab)</span>
          </Link>
          {section === 'Relationships' && (
            <ResourceRelationships
              key={`${base.id}:${base.lock_version}`}
              id={base.id}
            />
          )}
          <fieldset
            disabled={!editable || busy}
            className="min-w-0 p-4 [&_input:not([type=checkbox])]:h-10 [&_select]:h-10 [&_textarea]:h-24 [&_textarea]:min-h-24"
          >
            <legend className="sr-only">Descriptive metadata</legend>
            {section === 'System' && (
              <dl>
                {[
                  ['Created At', 'date_created_dtsi'],
                  ['Updated At', 'date_modified_dtsi'],
                  ['Modified', 'gbl_mdModified_dt'],
                ].map(([label, key]) => (
                  <div key={key}>
                    <dt>{label}</dt>
                    <dd>{String(base.metadata[key] ?? '—')}</dd>
                  </div>
                ))}
              </dl>
            )}
            {section === 'Collection Management' && (
              <dl className="mb-4 grid gap-2 sm:grid-cols-2">
                {[
                  ['ID', base.id],
                  ['Publication State', base.publication_state],
                  ['Source ID', base.source_id],
                  ['Set ID', base.set_id],
                ].map(([label, value]) => (
                  <div key={label}>
                    <dt className="font-medium">{label}</dt>
                    <dd className="break-all">{value ?? '—'}</dd>
                  </div>
                ))}
              </dl>
            )}
            <div className="grid grid-cols-1 items-start gap-x-5 gap-y-4 lg:grid-cols-2">
              {contract.fields
                .filter((field) => field.section === section)
                .map((field) => (
                  <Fragment key={field.name}>
                    <div
                      className={`min-w-0 ${field.multiline ? 'lg:col-span-2' : ''}`}
                    >
                      <div className="mb-1 flex min-h-6 items-center justify-between gap-2">
                        <label
                          className="text-sm font-medium leading-5"
                          title={field.name}
                          htmlFor={`resource-field-${field.name}`}
                        >
                          {field.label}
                          {field.required ? ' (required)' : ''}
                        </label>
                        {!field.required && (
                          <ActionButton
                            type="button"
                            className="shrink-0 rounded px-1 py-0.5 text-xs text-text-muted hover:bg-surface-muted hover:text-active"
                            aria-label={`${clears.includes(field.name) ? 'Undo clear for' : 'Clear'} ${field.label}`}
                            onClick={() => clear(field.name)}
                          >
                            {clears.includes(field.name)
                              ? 'Undo clear'
                              : 'Clear'}
                          </ActionButton>
                        )}
                      </div>
                      {clears.includes(field.name) ? (
                        <p className="rounded-md bg-active-soft p-3 text-sm text-primary">
                          This field will be cleared.
                        </p>
                      ) : (
                        <>
                          {field.suggestions?.length ? (
                            <datalist id={'options-' + field.name}>
                              {field.suggestions.map((s) => (
                                <option key={s} value={s} />
                              ))}
                            </datalist>
                          ) : null}
                          <FieldControl
                            field={field}
                            value={
                              Object.hasOwn(values, field.name)
                                ? values[field.name]
                                : base.metadata[field.name]
                            }
                            change={(value) => change(field.name, value)}
                          />
                        </>
                      )}
                    </div>

                    {field.name === 'dct_language_sm' && (
                      <dl>
                        <dt className="font-medium">Language String</dt>
                        <dd>{String(base.metadata.b1g_language_sm ?? '—')}</dd>
                      </dl>
                    )}
                    {field.name === 'dct_format_s' && (
                      <div className="lg:col-span-2">
                        <DistributionFields
                          resourceId={base.id}
                          links={links ?? base.distributions ?? []}
                          types={contract.distribution_types}
                          maximum={contract.maximum_values}
                          change={changeLinks}
                        />
                        <AccessLinks
                          rows={
                            access ??
                            Object.entries(base.metadata.b1g_access_s ?? {})
                              .filter(([, url]) => typeof url === 'string')
                              .map(([institution_code, url]) => ({
                                institution_code,
                                access_url: String(url),
                              }))
                          }
                          change={(next) => {
                            setPreview(null);
                            setSaved(null);
                            setAccess(next);
                          }}
                        />
                      </div>
                    )}
                  </Fragment>
                ))}
            </div>
          </fieldset>
        </div>
        {!!base.quality_warnings?.length && (
          <p className={ui.notice + ' col-span-full'}>
            {base.quality_warnings.join(' · ')}
          </p>
        )}
        {!!base.export_warnings?.length && (
          <details className="col-span-full px-4">
            <summary>
              OGM export warnings ({base.export_warnings.length})
            </summary>
            Review {base.export_warnings.join(', ')} before sharing OGM
            metadata. You can still save.
          </details>
        )}
        <div className="sticky bottom-0 z-20 col-span-full flex flex-wrap items-center justify-between gap-3 rounded-b-lg border-t border-border bg-surface px-4 py-2 [&_p]:mb-0 [&_p]:text-sm">
          <p role="status">{saveStatus()}</p>
          {preview && (
            <section aria-label="Published edit preview">
              <h3>Review public changes</h3>
              <dl>
                {Object.entries(preview.changes).map(([field, change]) => (
                  <div key={field}>
                    <dt>{field}</dt>
                    <dd>Before: {JSON.stringify(change.before)}</dd>
                    <dd>After: {JSON.stringify(change.after)}</dd>
                  </div>
                ))}
              </dl>
            </section>
          )}
          {editable && (
            <ActionButton
              type="submit"
              className={ui.primary}
              disabled={busy || !dirty || !!latest}
            >
              {published
                ? preview
                  ? busy
                    ? 'Saving published changes…'
                    : 'Confirm published changes'
                  : 'Preview published changes'
                : 'Save changes'}
            </ActionButton>
          )}
        </div>
      </form>
      {blocker.state === 'blocked' && (
        <DiscardDialog
          busy={busy}
          keep={() => blocker.reset()}
          discard={() => blocker.proceed()}
        />
      )}
    </section>
  );
}

function MetadataSections({
  sections,
  section,
  select,
}: {
  sections: string[];
  section: string;
  select: (name: string) => void;
}) {
  const sidebar = useRef<HTMLDivElement>(null);

  function choose(name: string) {
    select(name);
    // A sticky tab can be clicked well below the start of a long section.
    const column = sidebar.current;
    if (
      column &&
      column.getBoundingClientRect().top <
        parseFloat(getComputedStyle(column).scrollMarginTop)
    ) {
      column.scrollIntoView({ block: 'start' });
    }
  }

  function navigate(event: React.KeyboardEvent) {
    const index = sections.indexOf(section);
    const last = sections.length - 1;
    let next: number;
    switch (event.key) {
      case 'ArrowDown':
      case 'ArrowRight':
        next = index === last ? 0 : index + 1;
        break;
      case 'ArrowUp':
      case 'ArrowLeft':
        next = index === 0 ? last : index - 1;
        break;
      case 'Home':
        next = 0;
        break;
      case 'End':
        next = last;
        break;
      default:
        return;
    }
    event.preventDefault();
    choose(sections[next]);
    document.getElementById(`resource-tab-${next}`)?.focus();
  }

  return (
    <div
      ref={sidebar}
      className="border-b border-border bg-surface-subtle md:border-r md:border-b-0 lg:scroll-mt-[var(--header-height)]"
    >
      <label className="flex items-center gap-3 px-4 py-3 md:hidden">
        Section
        <SelectControl
          value={section}
          onChange={(event) => select(event.target.value)}
        >
          {sections.map((name) => (
            <option key={name}>{name}</option>
          ))}
        </SelectControl>
      </label>
      <div
        className="sticky top-0 hidden max-h-[calc(100dvh-4rem)] flex-col gap-0.5 overflow-y-auto p-2 md:flex lg:top-[var(--header-height)] lg:max-h-[calc(100dvh-var(--header-height)-4rem)]"
        role="tablist"
        aria-label="Resource metadata sections"
        aria-orientation="vertical"
      >
        {sections.map((name, index) => (
          <ActionButton
            key={name}
            type="button"
            className="min-h-10 shrink-0 scroll-mb-16 rounded-md px-3 py-2 text-left text-sm font-semibold text-primary hover:bg-active-soft aria-selected:bg-primary aria-selected:text-white"
            id={`resource-tab-${index}`}
            role="tab"
            aria-selected={section === name}
            aria-controls={`resource-panel-${index}`}
            tabIndex={section === name ? 0 : -1}
            onClick={() => choose(name)}
            onKeyDown={navigate}
          >
            {name}
          </ActionButton>
        ))}
      </div>
    </div>
  );
}

export function FieldControl({
  addLabel,
  field,
  value,
  change,
}: {
  addLabel?: string;
  field: Field;
  value: unknown;
  change: (value: unknown) => void;
}) {
  const id = `resource-field-${field.name}`;
  if (field.kind === 'list' || field.kind === 'integer_list') {
    const items = Array.isArray(value) ? value : [];
    return (
      <div className="min-w-0">
        <div className="max-h-64 overflow-y-auto">
          {items.map((item, index) => (
            <div
              className="mb-1 flex items-start gap-1 [&>input]:flex-1 [&>textarea]:flex-1"
              key={index}
            >
              {field.choices.length ? (
                <SelectControl
                  id={index === 0 ? id : undefined}
                  aria-label={field.label + ' ' + (index + 1)}
                  value={String(item)}
                  onChange={(event) =>
                    change(
                      items.map((old, i) =>
                        i === index ? event.target.value : old
                      )
                    )
                  }
                >
                  <option value="" disabled>
                    Choose a value
                  </option>
                  {item && !field.choices.includes(String(item)) ? (
                    <option>{String(item)}</option>
                  ) : null}
                  {field.choices.map((choice) => (
                    <option key={choice}>{choice}</option>
                  ))}
                </SelectControl>
              ) : field.multiline ? (
                <TextArea
                  id={index === 0 ? id : undefined}
                  aria-label={`${field.label} ${index + 1}`}
                  rows={2}
                  value={String(item)}
                  onChange={(event) =>
                    change(
                      items.map((old, i) =>
                        i === index ? event.target.value : old
                      )
                    )
                  }
                />
              ) : (
                <TextInput
                  id={index === 0 ? id : undefined}
                  aria-label={`${field.label} ${index + 1}`}
                  list={'options-' + field.name}
                  type={field.kind === 'integer_list' ? 'number' : 'text'}
                  placeholder={
                    field.control === 'Year range input'
                      ? 'YYYY-YYYY'
                      : undefined
                  }
                  pattern={
                    field.control === 'Year range input'
                      ? '[0-9]{4}-[0-9]{4}'
                      : undefined
                  }
                  value={String(item)}
                  onChange={(event) =>
                    change(
                      items.map((old, i) =>
                        i === index
                          ? field.kind === 'integer_list' &&
                            event.target.value !== ''
                            ? Number(event.target.value)
                            : event.target.value
                          : old
                      )
                    )
                  }
                />
              )}
              <ActionButton
                type="button"
                className="flex size-10 shrink-0 items-center justify-center rounded text-lg text-text-muted hover:bg-danger-soft hover:text-danger"
                title={`Remove ${field.label} ${index + 1}`}
                aria-label={`Remove ${field.label} ${index + 1}`}
                onClick={() => change(items.filter((_, i) => i !== index))}
              >
                ×
              </ActionButton>
            </div>
          ))}
        </div>
        <ActionButton
          id={items.length === 0 ? id : undefined}
          type="button"
          className={
            items.length
              ? 'rounded px-1 py-0.5 text-xs font-medium text-active hover:bg-active-soft'
              : 'h-10 w-full rounded-md border border-dashed border-control px-3 text-left text-sm text-text-muted hover:border-active hover:text-active'
          }
          onClick={() => change([...items, ''])}
        >
          {addLabel ?? `Add ${field.label.toLowerCase()}`}
        </ActionButton>
      </div>
    );
  }
  if (field.kind === 'boolean')
    return (
      <SelectControl
        id={id}
        value={value === undefined || value === null ? '' : String(value)}
        onChange={(event) => change(event.target.value === 'true')}
      >
        <option value="" disabled>
          Not supplied
        </option>
        <option value="true">Yes</option>
        <option value="false">No</option>
      </SelectControl>
    );
  if (field.choices.length)
    return (
      <SelectControl
        id={id}
        value={String(value ?? '')}
        onChange={(event) => change(event.target.value)}
      >
        <option value="" disabled>
          Choose a value
        </option>
        {value && !field.choices.includes(String(value)) ? (
          <option value={String(value)}>
            {String(value)} (imported legacy value)
          </option>
        ) : null}
        {field.choices.map((choice) => (
          <option key={choice}>{choice}</option>
        ))}
      </SelectControl>
    );
  return field.multiline ? (
    <TextArea
      id={id}
      rows={3}
      value={String(value ?? '')}
      onChange={(event) => change(event.target.value)}
    />
  ) : (
    <TextInput
      id={id}
      list={'options-' + field.name}
      type={field.control === 'Date picker' ? 'date' : 'text'}
      value={
        field.control === 'Date picker'
          ? String(value ?? '').slice(0, 10)
          : String(value ?? '')
      }
      onChange={(event) => change(event.target.value)}
    />
  );
}
function DistributionFields({
  resourceId,
  links,
  types,
  maximum,
  change,
}: {
  resourceId: string;
  links: Distribution[];
  types: Contract['distribution_types'];
  maximum: number;
  change: (value: Distribution[]) => void;
}) {
  const update = (index: number, patch: Partial<Distribution>) =>
    change(
      links.map((link, i) => (i === index ? { ...link, ...patch } : link))
    );
  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3>Distributions</h3>
        <DistributionExport
          scope={{ ids: resourceId }}
          className={ui.textAction}
        >
          Export saved Distributions CSV
        </DistributionExport>
      </div>
      <p>URLs are stored without fetching remote services.</p>
      <div className="mb-4 grid gap-3">
        {links.map((link, index) => (
          <div
            className="grid grid-cols-1 items-end gap-3 border-b border-border pb-4 md:grid-cols-2 xl:grid-cols-[minmax(10rem,1fr)_minmax(14rem,2fr)_minmax(8rem,1fr)_auto] [&_label]:min-w-0 [&_input]:mt-1 [&_select]:mt-1"
            key={index}
          >
            <label>
              Type {index + 1}
              <SelectControl
                id={`resource-field-distributions.${index}.distribution_type_id`}
                value={link.distribution_type_id}
                onChange={(event) =>
                  update(index, {
                    distribution_type_id: Number(event.target.value),
                  })
                }
              >
                {types.map((type) => (
                  <option key={type.id} value={type.id}>
                    {type.distribution_type}
                  </option>
                ))}
              </SelectControl>
            </label>
            <label>
              URL {index + 1}
              <TextInput
                id={`resource-field-distributions.${index}.url`}
                type="url"
                value={link.url}
                onChange={(event) => update(index, { url: event.target.value })}
              />
            </label>
            <label>
              Label {index + 1}
              <TextInput
                id={`resource-field-distributions.${index}.label`}
                value={link.label ?? ''}
                onChange={(event) =>
                  update(index, { label: event.target.value || null })
                }
              />
            </label>
            <div className="flex gap-2 [&_button]:rounded-md [&_button]:border [&_button]:border-border-strong [&_button]:bg-surface [&_button]:p-2 [&_button:hover]:bg-surface-muted">
              <ActionButton
                type="button"
                disabled={index === 0}
                aria-label={`Move Distribution ${index + 1} up`}
                onClick={() => {
                  const next = [...links];
                  [next[index - 1], next[index]] = [
                    next[index],
                    next[index - 1],
                  ];
                  change(next);
                }}
              >
                Up
              </ActionButton>
              <ActionButton
                type="button"
                aria-label={`Remove Distribution ${index + 1}`}
                onClick={() => change(links.filter((_, i) => i !== index))}
              >
                Remove
              </ActionButton>
            </div>
          </div>
        ))}
      </div>
      <ActionButton
        type="button"
        className={ui.secondary}
        disabled={links.length >= maximum}
        onClick={() =>
          change([
            ...links,
            { distribution_type_id: types[0].id, url: '', label: null },
          ])
        }
      >
        Add Distribution
      </ActionButton>
    </>
  );
}
