import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router';
import {
  ArrowUp,
  ArrowUpRight,
  ChevronDown,
  Columns2,
  ListFilter,
  LoaderCircle,
  Map as MapIcon,
  Plus,
  ScanLine,
  Square,
  SquarePen,
  TrainFront,
  X,
} from 'lucide-react';
import { Header } from '../layout/Header';
import { useConversation } from '../../context/ConversationContext';
import type { SearchReply, Discovery } from '../../utils/conversation';
import type { GeoDocument } from '../../types/api';
import './geoportal-chat.css';

const starters = [
  [MapIcon, 'Find illustrated bird’s-eye maps of big cities'],
  [TrainFront, 'Show me streetcar maps before 1940'],
  [ScanLine, 'Find aerial photos of Wisconsin from the 1950s'],
] as const;

function Welcome({
  send,
  scoped,
  total,
}: {
  send: (q: string) => void;
  scoped: boolean;
  total?: number;
}) {
  return (
    <div className="gc-welcome">
      <h2 className="text-2xl font-semibold text-gray-950 sm:text-3xl">
        {scoped ? 'Let’s explore these results' : 'What are you looking for?'}
      </h2>
      <p>
        {scoped
          ? 'Refine your search or choose records to view together.'
          : 'Describe a map, a place, or the data you need.'}
      </p>
      <div className="gc-starters">
        {starters.map(([Icon, text], i) => {
          const message = scoped
            ? [
                'Find historical maps',
                'Find transit maps',
                'Find aerial photographs',
              ][i]
            : text;
          return (
            <button key={text} onClick={() => send(message)}>
              <span>
                <Icon size={18} aria-hidden />
              </span>
              {message}
              <ArrowUpRight aria-hidden size={17} />
            </button>
          );
        })}
      </div>
      {scoped && total !== undefined && total > 0 && (
        <p>{total.toLocaleString()} catalog results</p>
      )}
    </div>
  );
}

function describeFilter([key, value]: [string, string]) {
  if (key.endsWith('[start]')) return 'From ' + value;
  if (key.endsWith('[end]')) return 'Through ' + value;
  if (key.startsWith('exclude_filters')) return 'Exclude ' + value;
  return value;
}

function DiscoveryResults({ discovery }: { discovery: Discovery }) {
  const { records, attempts } = discovery;
  return (
    <section aria-label="Catalog records" className="my-3">
      <h2 className="font-semibold text-brand">
        {records.length} {records.length === 1 ? 'record' : 'records'}
      </h2>
      {attempts.length > 0 && (
        <details className="gc-search-details">
          <summary>
            Search terms and filters <ChevronDown size={15} aria-hidden />
          </summary>
          <ol className="text-sm">
            {attempts.map((step, index) => {
              const params = new URLSearchParams(step.filters);
              params.set('q', step.term);
              const visible = step.filters.filter(
                ([key]) =>
                  !key.startsWith('include_filters[geo]') && key !== 'view'
              );
              return (
                <li key={index}>
                  <p>
                    {step.term || 'All subjects'} · {step.hits.toLocaleString()}{' '}
                    matches
                  </p>
                  {visible.map(([key, value], i) => (
                    <span
                      className="mr-2 inline-block rounded bg-gray-100 px-2 py-1"
                      key={i}
                    >
                      {describeFilter([key, value])}
                    </span>
                  ))}
                  {step.filters.some(([k]) =>
                    k.startsWith('include_filters[geo]')
                  ) &&
                    !params.has('geo_label') && <span>Map area · </span>}
                  <Link
                    className="text-blue-700 underline"
                    to={'/search?' + params}
                  >
                    Edit filters for this search
                  </Link>
                </li>
              );
            })}
          </ol>
        </details>
      )}
      <ol className="divide-y divide-gray-200">
        {records.map((record, index) => (
          <li key={record.id} className="flex gap-3 py-3">
            <span className="text-sm tabular-nums text-gray-500">
              {index + 1}
            </span>
            <div className="min-w-0">
              <Link
                className="font-semibold text-blue-700 underline"
                to={record.url}
              >
                {record.title}
              </Link>
              <p className="text-sm text-gray-700">{record.reason}</p>
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}

function announcement(reply: SearchReply) {
  const count = reply.discovery?.records.length ?? 0;
  if (!count) return reply.message ?? '';
  const total =
    count === 1
      ? '1 catalog record available.'
      : count + ' catalog records available.';
  return reply.message ? total + ' ' + reply.message : total;
}

export function GeoportalChat({
  results,
  total,
  scoped = false,
}: {
  results: GeoDocument[];
  total?: number;
  scoped?: boolean;
}) {
  const chat = useConversation();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const input = useRef<HTMLTextAreaElement>(null);
  const thread = useRef<HTMLDivElement>(null);
  const root = useRef<HTMLDivElement>(null);
  // Keep the server-rendered composer read-only until React can retain input.
  const [ready, setReady] = useState(false);
  useEffect(() => setReady(true), []);
  const [selecting, setSelecting] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const pending = chat?.pending;
  const failure = chat?.failure;
  const turns = chat?.turns;
  const draft = chat?.draft || '';
  // iOS Safari resizes the visual viewport independently of CSS viewport units.
  useEffect(() => {
    const vp = window.visualViewport;
    const el = root.current;
    if (!vp || !el) return;
    const sync = () => {
      if (vp.scale !== 1) return;
      el.style.height = vp.height + 'px';
      el.style.top = vp.offsetTop + 'px';
    };
    sync();
    vp.addEventListener('resize', sync);
    vp.addEventListener('scroll', sync);
    return () => {
      vp.removeEventListener('resize', sync);
      vp.removeEventListener('scroll', sync);
    };
  }, []);
  useEffect(() => {
    const el = input.current;
    if (el) {
      el.style.height = 'auto';
      el.style.height = Math.min(el.scrollHeight, 128) + 'px';
    }
  }, [draft]);
  useEffect(() => {
    const scroll = thread.current;
    if (!scroll) return;
    const last = scroll.querySelector<HTMLElement>('[data-latest]');
    if (last) scroll.scrollTop = last.offsetTop - 20;
  }, [turns, pending, failure]);

  if (!chat || !turns) return null;
  const ids = results.filter((r) => selected.includes(r.id)).map((r) => r.id);
  const latest = turns.at(-1);
  const attempt = pending || failure;
  const empty = !latest && !attempt;
  const activeFilters = Array.from(params.entries()).filter(
    ([key]) =>
      key === 'q' ||
      key === 'geo_label' ||
      key.startsWith('exclude_filters[') ||
      key.startsWith('fq[') ||
      (key.startsWith('include_filters[') &&
        !key.startsWith('include_filters[geo]'))
  );
  function removeFilter(key: string, value: string) {
    const next = new URLSearchParams(params);
    next.delete(key, value);
    if (key === 'geo_label')
      for (const k of Array.from(next.keys()))
        if (k.startsWith('include_filters[geo]')) next.delete(k);
    void navigate('/ask?' + next, { replace: true, preventScrollReset: true });
  }
  const reset = () => {
    chat.reset();
    setSelecting(false);
    setSelected([]);
    void navigate('/ask', { replace: true });
    input.current?.focus();
  };
  const send = (question: string) => {
    if (!question.trim() || pending) return;
    chat.ask(question, ids);
    chat.setDraft('');
    setSelecting(false);
    setSelected([]);
  };
  const fallback = new URLSearchParams(failure?.params);
  if (failure) {
    fallback.set('q', failure.message);
  }
  const catalogParams = new URLSearchParams(params);
  if (!catalogParams.has('view')) catalogParams.set('view', 'list');

  return (
    <div className="geo-chat bg-white text-gray-900" ref={root}>
      <Header
        searchControls={
          <div className="flex items-center justify-between gap-2 text-sm font-medium">
            <h1 id="ask-heading" className="sr-only">
              Geoportal Chat
            </h1>
            <Link
              to={'/search?' + catalogParams}
              className="inline-flex min-h-10 items-center gap-2 hover:underline"
            >
              <ListFilter size={17} aria-hidden />
              {scoped ? 'Results' : 'Catalog'}
              {scoped && total !== undefined && total > 0 && (
                <span>({total.toLocaleString()})</span>
              )}
            </Link>
            <button
              type="button"
              className="inline-flex min-h-10 items-center gap-2 hover:underline"
              onClick={reset}
            >
              <SquarePen size={17} aria-hidden /> New conversation
            </button>
          </div>
        }
      />
      <main className="gc-thread" aria-labelledby="ask-heading" ref={thread}>
        <div className="gc-flow">
          {empty && <Welcome send={send} total={total} scoped={scoped} />}
          {turns.map((turn, index) => (
            <article
              key={index}
              data-latest={
                !attempt && index === turns.length - 1 ? 'true' : undefined
              }
            >
              <p className="gc-user bg-blue-50 text-gray-900">
                <span className="sr-only">You </span>
                {turn.question}
              </p>
              {turn.message && <p>{turn.message}</p>}
              {turn.discovery && (
                <DiscoveryResults discovery={turn.discovery} />
              )}
            </article>
          ))}
          {attempt && (
            <article data-latest="true">
              <p className="gc-user bg-blue-50 text-gray-900">
                {attempt.message}
              </p>
              {pending && (
                <div className="gc-thinking">
                  <LoaderCircle
                    className="motion-safe:animate-spin"
                    size={18}
                    aria-hidden
                  />
                  Searching the catalog
                  <span aria-hidden="true">…</span>
                </div>
              )}
              {failure && (
                <div role="alert" className="gc-failure">
                  <p>{failure.reason}</p>
                  <button onClick={chat.retry}>Retry</button>
                  <Link to={'/search?' + fallback} onClick={chat.reset}>
                    Search as keywords
                  </Link>
                </div>
              )}
            </article>
          )}
          {!attempt && scoped && (
            <div
              aria-label="Current search"
              className="my-3 flex flex-wrap items-center gap-2 text-sm"
            >
              {activeFilters.map(
                ([k, v]) =>
                  v && (
                    <button
                      type="button"
                      className="inline-flex items-center gap-1 rounded border px-2 py-1 text-brand"
                      key={k + v}
                      onClick={() => removeFilter(k, v)}
                      aria-label={'Remove ' + v}
                    >
                      {describeFilter([k, v])}
                      <X size={14} aria-hidden />
                    </button>
                  )
              )}
              <Link className="underline" to={'/search?' + catalogParams}>
                Edit filters
              </Link>
            </div>
          )}
        </div>
      </main>
      <footer className="gc-bottom">
        <div className="gc-composer">
          {selecting && (
            <div className="gc-select">
              <h2>Select records ({ids.length}/5)</h2>
              <div>
                {results.map((r) => (
                  <label key={r.id}>
                    <input
                      type="checkbox"
                      checked={ids.includes(r.id)}
                      disabled={ids.length >= 5 && !ids.includes(r.id)}
                      onChange={(e) =>
                        setSelected(
                          e.target.checked
                            ? [...ids, r.id]
                            : ids.filter((id) => id !== r.id)
                        )
                      }
                    />
                    {r.attributes?.ogm?.dct_title_s || r.id}
                  </label>
                ))}
              </div>
              {ids.length > 0 && (
                <button
                  onClick={() => send('Show the selected records.')}
                  disabled={!!pending}
                >
                  <Columns2 size={16} />
                  Show selected records
                </button>
              )}
            </div>
          )}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              send(draft);
            }}
          >
            {!!results.length && (
              <button
                type="button"
                aria-label="Select records"
                title="Choose records to view together"
                aria-expanded={selecting}
                className="gc-add"
                onClick={() => setSelecting(!selecting)}
              >
                {selecting ? <X size={19} /> : ids.length || <Plus size={21} />}
              </button>
            )}
            <textarea
              rows={1}
              ref={input}
              value={draft}
              maxLength={1200}
              onChange={(e) => chat.setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (
                  e.key === 'Enter' &&
                  !e.shiftKey &&
                  !e.nativeEvent.isComposing
                ) {
                  e.preventDefault();
                  send(draft);
                }
              }}
              readOnly={!ready}
              aria-label="Message Geoportal"
              placeholder={
                ids.length
                  ? 'Show selected records…'
                  : latest
                    ? 'Ask a follow-up…'
                    : 'Message Geoportal…'
              }
            />
            {pending ? (
              <button
                type="button"
                aria-label="Stop search"
                className="gc-send bg-brand text-white"
                onClick={(event) => {
                  // React reuses this button as Send before the click finishes.
                  event.preventDefault();
                  chat.cancel();
                  if (!draft) chat.setDraft(pending.message);
                }}
              >
                <Square size={15} fill="currentColor" />
              </button>
            ) : (
              <button
                className="gc-send bg-brand text-white"
                aria-label="Send message"
                disabled={!draft.trim()}
              >
                <ArrowUp size={21} />
              </button>
            )}
          </form>
        </div>
        <div className="gc-disclosure">
          Uses OpenAI to plan searches. Omit personal details.
        </div>
        <span
          className="sr-only"
          role="status"
          aria-live="polite"
          aria-atomic="true"
        >
          {pending ? (
            'Searching the catalog'
          ) : !failure && latest ? (
            <span key={turns.length}>{announcement(latest)}</span>
          ) : (
            ''
          )}
        </span>
      </footer>
    </div>
  );
}
