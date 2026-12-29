import { SourcePicker } from '../sources/SourcePicker';
import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router';
import { resourceApiPath } from '../urlIds';
import { saveResourceSet } from './resourceSet';
import { ui } from '../ui/styles';
import { ActionButton, TextInput } from '../ui/controls';
import { request, setBase, type Page, type SetRecord } from '../sets/api';
import type { Resource } from './ResourcePages';

type SetChoice = Pick<SetRecord, 'set_id' | 'title' | 'source_id' | 'status'>;

/** Standard editor field: show, assign, change or clear the managing Set. */
export function ResourceSetField<T extends Resource>({
  item,
  disabled,
  onSavingChange,
  onChanged,
}: {
  item: T;
  disabled?: boolean;
  onSavingChange: (saving: boolean) => void;
  /** committed is the version the Set change saved; current may be newer. */
  onChanged: (current: T, committed: number) => void;
}) {
  const [open, setOpen] = useState(false);
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  async function choose(target: string | null, source?: string | null) {
    if (disabled) return;
    onSavingChange(true);
    setError('');
    setStatus('');
    try {
      const saved = await saveResourceSet(item, target, undefined, source);
      const current = await request<T>(resourceApiPath(item.id));
      onChanged(current, saved.lock_version);
      setOpen(false);
      setStatus(
        target
          ? `Managing Set changed to ${current.set_title ?? target}.`
          : 'Resource is now standalone.'
      );
    } catch (failure) {
      setError((failure as Error).message || 'Could not change the Set.');
    } finally {
      onSavingChange(false);
    }
  }
  return (
    <div
      className="grid gap-2 border-b border-border px-4 py-3 text-sm"
      role="group"
      aria-labelledby="resource-set-label"
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <span id="resource-set-label" className="font-semibold">
          Set
        </span>
        {item.set_id ? (
          <span>
            {item.set_deleted ? (
              <>{item.set_title} (deleted)</>
            ) : (
              <Link to={`/sets/${item.set_id}`}>{item.set_title}</Link>
            )}
            {item.source_id && (
              <>
                {' · '}Source{' '}
                <Link to={`/sources/${item.source_id}`}>{item.source_id}</Link>
              </>
            )}
          </span>
        ) : (
          <span className="text-text-secondary">None (standalone)</span>
        )}
        {item.can_associate && (
          <>
            <ActionButton
              type="button"
              className={ui.textAction}
              disabled={disabled}
              aria-expanded={open}
              onClick={() => setOpen(!open)}
            >
              {item.set_id ? 'Change Set' : 'Assign Set'}
            </ActionButton>
            {item.set_id && (
              <ActionButton
                type="button"
                className={ui.textAction}
                disabled={disabled}
                onClick={() => void choose(null)}
              >
                Remove from Set
              </ActionButton>
            )}
          </>
        )}
      </div>
      {!item.set_id && (
        <SourcePicker
          compact
          canRead
          canUse={!!item.can_associate && !disabled}
          saved={item.source_id ?? null}
          value={item.source_id ?? null}
          change={(id) => void choose(null, id)}
        />
      )}
      {status && (
        <p role="status" className={ui.saved}>
          {status}
        </p>
      )}
      {error && (
        <p role="alert" className="text-danger">
          {error}
        </p>
      )}
      {open && (
        <SetPicker
          current={item.set_id}
          disabled={disabled}
          onChoose={(choice) => void choose(choice.set_id)}
        />
      )}
    </div>
  );
}

export function SetPicker({
  current,
  disabled,
  onChoose,
  label = 'Find a Set',
}: {
  current?: string | null;
  disabled?: boolean;
  onChoose: (choice: SetChoice) => void;
  label?: string;
}) {
  const [q, setQ] = useState('');
  const [choices, setChoices] = useState<SetChoice[]>([]);
  const [failed, setFailed] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    input.current?.focus();
  }, []);
  useEffect(() => {
    let active = true;
    // status=all includes retired Sets for staff allowed to see them.
    request<Page<SetRecord>>(
      `${setBase}?q=${encodeURIComponent(q)}&status=all&limit=25`
    )
      .then((page) => {
        if (!active) return;
        setChoices(page.items.filter((item) => item.set_id !== current));
        setFailed(false);
      })
      .catch(() => {
        if (!active) return;
        setChoices([]);
        setFailed(true);
      });
    return () => {
      active = false;
    };
  }, [q, current]);
  return (
    <div className="grid max-w-xl gap-2">
      <label htmlFor="resource-set-search">{label}</label>
      <TextInput
        id="resource-set-search"
        ref={input}
        type="search"
        value={q}
        onChange={(event) => setQ(event.target.value)}
        onKeyDown={(event) => {
          // The picker sits inside the metadata form; Enter must not save metadata.
          if (event.key === 'Enter') event.preventDefault();
        }}
      />
      {failed && (
        <p role="alert">Sets unavailable. Change the search to retry.</p>
      )}
      <ul className="max-h-64 space-y-1 overflow-y-auto p-1">
        {choices.map((choice) => (
          <li key={choice.set_id}>
            <ActionButton
              type="button"
              className={ui.choice}
              disabled={disabled}
              onClick={() => onChoose(choice)}
            >
              {choice.title} ({choice.set_id})
              {choice.status === 'retired' ? ' · retired' : ''}
            </ActionButton>
          </li>
        ))}
      </ul>
      {!failed && !choices.length && <p>No matching Sets.</p>}
    </div>
  );
}
