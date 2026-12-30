import { useRef, useState, type FormEvent } from 'react';
import { request } from '../api';
import { Load } from '../sources/SourceBrowse';
import { DataTable, TextArea, TextInput } from '../ui/controls';
import { ui } from '../ui/styles';
import { workflowCatalogUrl, type WorkflowEntry } from './catalog';

type ManagedEntry = WorkflowEntry & {
  edit_token: string;
  used_by_sets: boolean;
  used_by_lifecycles: boolean;
};
type Action =
  { kind: 'create' } | { kind: 'edit' | 'delete'; entry: ManagedEntry };

type Session = {
  actor: { kind: string; permissions: string[]; set_ids: string[] | null };
};

export function WorkflowCatalogPage() {
  return (
    <Load<Session> url="/api/v1/admin/session">
      {({ actor }) => (
        <Catalog
          canManage={
            actor.kind === 'user' &&
            actor.set_ids === null &&
            actor.permissions.some((permission) =>
              ['identity:manage', 'workflow-catalog:manage'].includes(
                permission
              )
            )
          }
        />
      )}
    </Load>
  );
}

function Catalog({ canManage }: { canManage: boolean }) {
  const [revision, reload] = useState(0);
  const [message, setMessage] = useState('');
  const [action, setAction] = useState<Action | null>(null);
  function saved(message: string) {
    setMessage(message);
    setAction(null);
    reload(revision + 1);
  }
  function choose(action: Action) {
    setMessage('');
    setAction(action);
  }
  return (
    <main id="main-content" className={ui.page}>
      <h1>Workflows</h1>
      <p className={ui.intro}>
        {canManage
          ? 'Manage the workflows available in the Set editor. Changes apply to every Set that uses the workflow.'
          : 'Choose one of these workflows when editing a Set. An administrator can change the catalog.'}
      </p>
      <p role="status" className={ui.saved}>
        {message}
      </p>
      <Load<(WorkflowEntry | ManagedEntry)[]>
        key={revision}
        url={
          canManage ? workflowCatalogUrl + '/management' : workflowCatalogUrl
        }
      >
        {(entries) =>
          action ? (
            <WorkflowForm
              key={
                action.kind === 'create' ? 'create' : action.entry.workflow_id
              }
              action={action}
              cancel={() => {
                setAction(null);
                reload(revision + 1);
              }}
              saved={saved}
            />
          ) : (
            <>
              {canManage && (
                <div className={ui.toolbar}>
                  <button
                    className={ui.primary}
                    onClick={() => choose({ kind: 'create' })}
                  >
                    New workflow
                  </button>
                </div>
              )}
              {entries.length === 0 ? (
                <p>No workflows yet.</p>
              ) : (
                <div className={ui.tableRegion}>
                  <DataTable aria-label="Workflow catalog">
                    <thead>
                      <tr>
                        <th>Workflow</th>
                        <th>Description</th>
                        <th>Acquisition mode</th>
                        {canManage && <th>Actions</th>}
                      </tr>
                    </thead>
                    <tbody>
                      {entries.map((entry) => (
                        <tr key={entry.workflow_id}>
                          <th scope="row">
                            {entry.label}
                            <code className={ui.code}>{entry.workflow_id}</code>
                          </th>
                          <td className="whitespace-pre-wrap">
                            {entry.description || '—'}
                          </td>
                          <td>{entry.acquisition_mode || '—'}</td>
                          {canManage && 'edit_token' in entry && (
                            <td>
                              <button
                                className={ui.textAction}
                                aria-label={'Edit ' + entry.label}
                                onClick={() => choose({ kind: 'edit', entry })}
                              >
                                Edit
                              </button>
                              {entry.used_by_sets ? (
                                <span>Used by Sets</span>
                              ) : entry.used_by_lifecycles ? (
                                <span>Used by a legacy Lifecycle</span>
                              ) : (
                                <button
                                  className={ui.textAction}
                                  aria-label={'Delete ' + entry.label}
                                  onClick={() =>
                                    choose({ kind: 'delete', entry })
                                  }
                                >
                                  Delete
                                </button>
                              )}
                            </td>
                          )}
                        </tr>
                      ))}
                    </tbody>
                  </DataTable>
                </div>
              )}
            </>
          )
        }
      </Load>
    </main>
  );
}

function WorkflowForm({
  action,
  cancel,
  saved,
}: {
  action: Action;
  cancel: () => void;
  saved: (message: string) => void;
}) {
  const [draft, setDraft] = useState<WorkflowEntry>(
    action.kind === 'create'
      ? { workflow_id: '', label: '', description: '', acquisition_mode: '' }
      : action.entry
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const receipt = useRef<{ body: string; key: string } | null>(null);
  const deleting = action.kind === 'delete';
  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError('');
    const { workflow_id, label, description, acquisition_mode } = draft;
    const fields = { label, description, acquisition_mode };
    const body = JSON.stringify(
      action.kind === 'create'
        ? { ...fields, workflow_id }
        : deleting
          ? { edit_token: action.entry.edit_token }
          : { ...fields, edit_token: action.entry.edit_token }
    );
    if (receipt.current?.body !== body)
      receipt.current = { body, key: crypto.randomUUID() };
    try {
      const result = await request<WorkflowEntry>(
        action.kind === 'create'
          ? workflowCatalogUrl
          : workflowCatalogUrl + '/' + encodeURIComponent(workflow_id),
        {
          method: deleting
            ? 'DELETE'
            : action.kind === 'create'
              ? 'POST'
              : 'PUT',
          headers: {
            'Content-Type': 'application/json',
            'X-GEOMG-Request': '1',
            'Idempotency-Key': receipt.current.key,
          },
          body,
        }
      );
      saved(
        deleting
          ? 'Deleted ' + result.label + '.'
          : 'Saved ' + result.label + '.'
      );
    } catch (failure) {
      setError((failure as Error).message);
      setBusy(false);
    }
  }
  return (
    <form className={ui.form} onSubmit={submit}>
      <h2>
        {deleting
          ? 'Delete ' + draft.label + '?'
          : action.kind === 'create'
            ? 'New workflow'
            : 'Edit workflow'}
      </h2>
      {deleting ? (
        <p>
          Deleting workflow <code>{draft.workflow_id}</code> removes it from the
          Set editor.
        </p>
      ) : (
        <fieldset disabled={busy} className={ui.fieldGrid}>
          <label className={ui.field}>
            Workflow ID
            <TextInput
              value={draft.workflow_id}
              readOnly={action.kind !== 'create'}
              required
              maxLength={128}
              pattern="[A-Za-z0-9_\-]+"
              onChange={(e) =>
                setDraft({ ...draft, workflow_id: e.target.value })
              }
            />
            {action.kind === 'create' && (
              <small>
                Use letters, numbers, underscores, or hyphens. The ID is
                permanent.
              </small>
            )}
          </label>
          <label className={ui.field}>
            Label
            <TextInput
              value={draft.label}
              required
              pattern=".*\S.*"
              maxLength={250}
              onChange={(e) => setDraft({ ...draft, label: e.target.value })}
            />
          </label>
          <label className={ui.field}>
            Description
            <TextArea
              value={draft.description}
              onChange={(e) =>
                setDraft({ ...draft, description: e.target.value })
              }
            />
          </label>
          <label className={ui.field}>
            Acquisition mode
            <TextInput
              value={draft.acquisition_mode}
              maxLength={64}
              onChange={(e) =>
                setDraft({ ...draft, acquisition_mode: e.target.value })
              }
            />
          </label>
        </fieldset>
      )}
      {error && (
        <p className={ui.error} role="alert">
          {error}
        </p>
      )}
      <div className={ui.actions}>
        <button disabled={busy} className={ui.primary}>
          {deleting ? 'Delete workflow' : 'Save workflow'}
        </button>
        <button
          disabled={busy}
          type="button"
          className={ui.secondary}
          onClick={cancel}
        >
          Cancel
        </button>
      </div>
    </form>
  );
}
