import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router';
import {
  ArrowUp,
  ArrowUpRight,
  Check,
  ChevronDown,
  ChevronRight,
  Clipboard,
  Columns2,
  ListFilter,
  LoaderCircle,
  Map as MapIcon,
  Plus,
  ScanLine,
  Square,
  SquarePen,
  ThumbsDown,
  ThumbsUp,
  TrainFront,
  X,
} from 'lucide-react';
import { Header } from '../layout/Header';
import { useConversation } from '../../context/ConversationContext';
import { pushDataLayerEvent } from '../../services/analytics';
import type { Answer, Evidence, VisualMatch } from '../../utils/conversation';
import type { GeoDocument } from '../../types/api';
import './geoportal-chat.css';

const starters = [
  [MapIcon, 'Find illustrated bird’s-eye maps of big cities'],
  [TrainFront, 'Show me streetcar maps of Minneapolis before 1940'],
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
          ? 'Ask about this search or choose records to compare.'
          : 'Describe a map, a place, or the data you need.'}
      </p>
      <div className="gc-starters">
        {starters.map(([Icon, text], i) => {
          const message = scoped
            ? [
                'Which records should I look at first?',
                'Which of these maps are publicly available?',
                'What years do these records cover?',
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

function Sources({
  items,
  title = 'Sources',
}: {
  items: Evidence[];
  title?: string;
}) {
  if (!items.length) return null;
  return (
    <details className="gc-sources">
      <summary>
        <span>
          {title} ({items.length})
        </span>
        <ChevronDown size={15} aria-hidden />
      </summary>
      <ol>
        {items.map((item, i) => (
          <li key={item.id}>
            <Link
              to={item.url}
              onClick={() => pushDataLayerEvent('conversation_source_open')}
            >
              {i + 1}. {item.title}
              <ArrowUpRight size={14} aria-hidden />
            </Link>
            {item.field.includes(' · ') && (
              <p className="text-sm text-gray-600">{item.field}</p>
            )}
            <blockquote>{item.excerpt}</blockquote>
          </li>
        ))}
      </ol>
    </details>
  );
}

function Previews({ items }: { items: VisualMatch[] }) {
  if (!items.length) return null;
  return (
    <ul aria-label="Visual matches" className="gc-previews">
      {items.map((item) => (
        <li key={item.id}>
          <Link
            to={item.url}
            onClick={() => pushDataLayerEvent('conversation_visual_open')}
          >
            <img src={item.preview} alt="" />
            <span className="gc-record-title">{item.title}</span>
            <span className="gc-record-period">
              {item.period}
              <ArrowUpRight aria-hidden size={16} />
            </span>
          </Link>
          {item.description && (
            <details>
              <summary>
                AI image description
                <ChevronDown size={14} aria-hidden />
              </summary>
              <p>{item.description}</p>
            </details>
          )}
        </li>
      ))}
    </ul>
  );
}

function CitedText({ turn }: { turn: Answer }) {
  return (
    <div className="gc-prose">
      {turn.answer.split('\n').map((line, i) => {
        const source = turn.citations[i];
        return (
          <p key={i} className="flow-root">
            {source ? (
              <>
                {source.preview && (
                  <Link
                    to={source.url}
                    aria-label={'Open previewed record, ' + source.title}
                    className="float-right mb-2 ml-3 rounded-md border border-gray-200 bg-gray-50"
                    onClick={() =>
                      pushDataLayerEvent('conversation_source_open')
                    }
                  >
                    <img
                      className="h-28 w-28 rounded-md object-contain sm:h-36 sm:w-44"
                      src={source.preview}
                      alt=""
                    />
                  </Link>
                )}
                {line.replace(/ \[\d+\]$/, '')}{' '}
                <Link
                  to={source.url}
                  className="gc-citation"
                  aria-label={'Source ' + (i + 1) + ', ' + source.title}
                  onClick={() => pushDataLayerEvent('conversation_source_open')}
                >
                  {i + 1}
                </Link>
              </>
            ) : (
              line
            )}
          </p>
        );
      })}
    </div>
  );
}

function ResearchSources({ turn }: { turn: Answer }) {
  const groups = turn.evidence_groups;
  if (!groups) return null;
  const cited = new Set(turn.citations.map((item) => item.id));
  const more = groups.recommendations.filter((item) => !cited.has(item.id));
  const renderRecord = (item: Evidence) => (
    <li key={item.id} className="flow-root my-3">
      <Link
        to={item.url}
        className="font-semibold text-blue-700 underline"
        onClick={() => pushDataLayerEvent('conversation_source_open')}
      >
        {item.preview && (
          <img
            src={item.preview}
            alt=""
            loading="lazy"
            className="float-right ml-3 mb-2 h-24 w-24 rounded border object-contain"
          />
        )}
        {item.title}
      </Link>
      {turn.steps?.map((step, i) => {
        const check = step.assessments?.find((a) => a.id === item.id);
        if (!check || !['supported', 'partial'].includes(check.fit))
          return null;
        return (
          <div key={i} className="mt-1 text-sm">
            <strong>{step.topic}</strong>
            {check.use && <p>{check.use}</p>}
            {check.fit === 'partial' && (
              <p className="text-gray-700">
                <strong>Check first</strong> · {check.detail}
              </p>
            )}
          </div>
        );
      })}
      <details className="gc-sources">
        <summary>
          Catalog excerpt <ChevronDown size={14} aria-hidden />
        </summary>
        <blockquote>{item.excerpt}</blockquote>
      </details>
    </li>
  );
  return (
    <>
      {groups.recommendations.map(
        (item) =>
          cited.has(item.id) &&
          turn.steps?.map((step, i) => {
            const partial = step.assessments?.find(
              (a) => a.id === item.id && a.fit === 'partial'
            );
            return partial ? (
              <p key={item.id + i} className="my-2 text-sm text-gray-700">
                <strong>
                  {item.title} · {step.topic}
                </strong>{' '}
                · {partial.detail}
              </p>
            ) : null;
          })
      )}
      {more.length > 0 && (
        <details className="gc-sources" open={!turn.citations.length}>
          <summary>
            More recommendations ({more.length}){' '}
            <ChevronDown size={14} aria-hidden />
          </summary>
          <ul>{more.map(renderRecord)}</ul>
        </details>
      )}
      {!!groups.leads.length && (
        <section aria-label="Research leads" className="mt-4 border-t pt-3">
          <h3 className="font-semibold text-brand">
            Research leads ({groups.leads.length})
          </h3>
          <p className="text-sm text-gray-600">
            These records may help with part of your question. Check the
            limitations before using them.
          </p>
          <ul>{groups.leads.slice(0, 1).map(renderRecord)}</ul>
          {groups.leads.length > 1 && (
            <details className="gc-sources">
              <summary>
                More leads ({groups.leads.length - 1}){' '}
                <ChevronDown size={14} aria-hidden />
              </summary>
              <ul>{groups.leads.slice(1).map(renderRecord)}</ul>
            </details>
          )}
        </section>
      )}
    </>
  );
}

function MatchCount({ turn }: { turn: Answer }) {
  const total = turn.total_count;
  if (total == null || (total === 0 && !turn.visual_matches?.length))
    return null;
  const query = new URLSearchParams(turn.search_url.split('?')[1]);
  const classes = [
    ...query.getAll('include_filters[gbl_resourceClass_sm][]'),
    ...query.getAll('fq[gbl_resourceClass_sm][]'),
  ];
  const noun = classes.length === 1 && classes[0] === 'Maps' ? 'map' : 'record';
  const count = total.toLocaleString() + ' ' + noun + (total === 1 ? '' : 's');
  if (!query.has('view')) query.set('view', 'list');
  const visual = turn.visual_matches?.length || 0;
  const cited = turn.citations.length;
  return (
    <p className="mb-3">
      <Link
        to={'/search?' + query}
        className="font-semibold text-blue-700 underline"
      >
        {count}
      </Link>{' '}
      {query.has('research_set')
        ? 'in your research shortlist.'
        : (total === 1 ? 'matches' : 'match') + ' your catalog search.'}
      {query.has('research_set') && turn.catalog_total != null && (
        <> The keyword search found {turn.catalog_total.toLocaleString()}.</>
      )}
      {turn.inspected_count != null && turn.inspected_count > 0 && (
        <span className="block text-sm text-gray-600">
          {turn.steps?.some((s) => s.fit) ? (
            <>
              {' '}
              {turn.supported_count} of {turn.inspected_count} reviewed{' '}
              {turn.inspected_count === 1
                ? 'record supports'
                : 'records support'}{' '}
              at least one research need.
            </>
          ) : (
            <>
              Reviewed {turn.inspected_count} records. {turn.supported_count}{' '}
              with matching subject terms.
            </>
          )}
          {visual > 0 ? ' Image similarity is a lead.' : ''}
        </span>
      )}
      {visual > 0
        ? ` Image search also suggested ${visual} ${visual === 1 ? 'preview' : 'previews'}.`
        : !turn.evidence_groups && cited > 0 && cited < total
          ? ` Here ${cited === 1 ? 'is' : 'are'} ${cited} to explore.`
          : null}
    </p>
  );
}

const recordLabels = {
  supported: 'Supported',
  partial: 'Partial',
  rejected: 'Rejected',
  unchecked: 'Unchecked',
};

const sourceLabels = {
  supported: 'Supported by catalog evidence',
  partial: 'Partial lead',
  missing: 'No verified source',
  unchecked: 'Source check unavailable',
};

type Checks = NonNullable<NonNullable<Answer['steps']>[number]['assessments']>;

function RecordChecks({ checks }: { checks: Checks }) {
  const background = checks.filter((item) => item.reason === 'background');
  const list = (items: Checks) => (
    <ul className="divide-y divide-gray-200">
      {items.map((check) => (
        <li key={check.id} className="break-words py-2">
          <strong>
            {check.reason === 'background'
              ? 'Background'
              : recordLabels[check.fit]}
          </strong>{' '}
          ·{' '}
          {check.id === '.' || check.id === '..' ? (
            check.title
          ) : (
            <Link
              className="text-blue-700 underline"
              to={'/resources/' + encodeURIComponent(check.id)}
            >
              {check.title}
            </Link>
          )}
          {check.rechecked_from && (
            <span className="ml-1 text-xs text-gray-600">Rechecked</span>
          )}
          {check.fact && (
            <span className="ml-1 text-xs text-gray-600">
              {check.fact === 'date_conflict'
                ? 'Date checked against catalog'
                : 'Input verified in catalog heading'}
            </span>
          )}
          {!check.fact && check.repair && (
            <span className="ml-1 text-xs text-gray-600">
              {check.repair === 'component'
                ? 'Input verified in excerpt'
                : 'Wording corrected from excerpt'}
            </span>
          )}
          {check.fit === 'supported' && check.use && (
            <p className="mt-1">{check.use}</p>
          )}
          {check.fit === 'partial' && check.use && (
            <div className="mt-1">
              <p>
                <strong>Useful for</strong> · {check.requirement}
              </p>
              <p>{check.use}</p>
            </div>
          )}
          <p>{check.detail}</p>
          {check.excerpt && (
            <blockquote className="mt-1 border-l-2 border-gray-300 pl-2 text-gray-600">
              {check.excerpt}
            </blockquote>
          )}
          {!!check.evidence?.length && (
            <details className="mt-2 text-sm">
              <summary className="cursor-pointer text-blue-700">
                Catalog evidence ({check.evidence.length})
              </summary>
              <p className="mt-1 text-gray-600">
                AI groups quoted metadata by topic. Check the source for
                context.
              </p>
              <dl>
                {check.evidence.map((item, index) => (
                  <div className="mt-2" key={index}>
                    <dt className="font-semibold capitalize">
                      {item.kind.replaceAll('_', ' ')}
                    </dt>
                    <dd>
                      {item.value}
                      {item.excerpt !== item.value && (
                        <blockquote className="border-l-2 pl-2 text-gray-600">
                          {item.excerpt}
                        </blockquote>
                      )}
                      <span className="block text-xs text-gray-600">
                        {item.origin === 'extraction'
                          ? 'AI extraction'
                          : 'Catalog'}{' '}
                        · {item.field}
                      </span>
                    </dd>
                  </div>
                ))}
              </dl>
            </details>
          )}
        </li>
      ))}
    </ul>
  );
  return (
    <section className="mt-3" aria-label="Record checks">
      <strong>Record checks ({checks.length})</strong>
      {list(checks.filter((item) => item.reason !== 'background'))}
      {background.length > 0 && (
        <details className="mt-2">
          <summary className="cursor-pointer text-blue-700">
            Background only ({background.length})
          </summary>
          {list(background)}
        </details>
      )}
    </section>
  );
}

function Reply({ turn }: { turn: Answer }) {
  const [rating, setRating] = useState<boolean | null>(null);
  const [copied, setCopied] = useState(false);
  const previews = turn.visual_matches || [];
  const copy = async () => {
    const text = [
      turn.visual_answer,
      turn.search_note,
      turn.answer,
      ...(turn.steps ?? []).map((s) =>
        s.fit ? s.topic + ' · ' + sourceLabels[s.fit] : ''
      ),
      ...(turn.compatibility ?? []),
      turn.method,
      ...(turn.external_sources ?? []).map(
        (s) => s.title + ' ' + s.url + ' ' + s.detail
      ),
      ...(turn.evidence_groups?.recommendations ?? turn.citations).map(
        (c) => c.title + ' ' + new URL(c.url, window.location.origin)
      ),
      ...(turn.evidence_groups?.leads ?? []).map((c) =>
        [
          'Research lead · ' +
            c.title +
            ' ' +
            new URL(c.url, window.location.origin),
          ...(turn.steps ?? []).flatMap(
            (step) =>
              step.assessments
                ?.filter((a) => a.id === c.id && a.fit === 'partial')
                .map((a) => a.detail) ?? []
          ),
        ].join(' ')
      ),
      ...previews.map(
        (c) => c.title + ' ' + new URL(c.url, window.location.origin)
      ),
    ]
      .filter(Boolean)
      .join('\n');
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  };
  return (
    <div className="gc-assistant">
      <div className="mb-2 font-semibold text-brand">Geoportal</div>
      <MatchCount turn={turn} />
      {!!turn.unavailable?.length && (
        <p role="status">
          Partial search. Unavailable sources include{' '}
          {turn.unavailable.join(', ')}.
        </p>
      )}
      {turn.visual_answer && <p>{turn.visual_answer}</p>}
      {turn.search_note && (
        <p className={turn.visual_answer ? 'gc-note' : ''}>
          {turn.search_note}
        </p>
      )}
      {turn.related_url && turn.related_count ? (
        <p className="my-3">
          A broader search for “{turn.related_topic}” found{' '}
          <Link
            className="font-semibold text-blue-700 underline"
            to={turn.related_url}
          >
            {turn.related_count.toLocaleString()}{' '}
            {turn.related_count === 1 ? 'record' : 'records'}
          </Link>
          .
        </p>
      ) : null}
      <Previews items={previews} />
      {!!turn.evidence_groups?.recommendations.length && (
        <h3 className="mt-3 mb-2 font-semibold text-brand">
          Recommendations ({turn.evidence_groups.recommendations.length})
        </h3>
      )}
      {previews.length && turn.citations.length ? (
        <details className="gc-sources">
          <summary>
            More from the catalog
            <ChevronDown aria-hidden size={15} />
          </summary>
          <CitedText turn={turn} />
        </details>
      ) : (
        !turn.visual_answer && <CitedText turn={turn} />
      )}
      <ResearchSources turn={turn} />
      {turn.steps?.length &&
      (turn.steps.length > 1 ||
        turn.steps.some((s) => s.fit || s.tried.length > 1)) ? (
        <ul className="my-3 space-y-1 text-sm text-gray-700">
          {turn.steps.map((step, i) => (
            <li key={i}>
              <strong>{step.topic || 'Selected filters'}</strong> ·{' '}
              {step.fit ? (
                sourceLabels[step.fit]
              ) : (
                <>
                  {step.count} direct {step.count === 1 ? 'match' : 'matches'}{' '}
                  in records checked
                </>
              )}
              {step.sources?.map((id) => {
                const index = turn.citations.findIndex((c) => c.id === id);
                return index < 0 ? null : (
                  <Link
                    key={id}
                    to={turn.citations[index].url}
                    className="ml-1 text-blue-700 underline"
                    aria-label={turn.citations[index].title}
                  >
                    [{index + 1}]
                  </Link>
                );
              })}
              {step.probes?.length || step.assessments?.length ? (
                <details className="my-1">
                  <summary className="cursor-pointer text-blue-700">
                    How I searched
                  </summary>
                  {!!step.indispensable?.length && (
                    <p>
                      <strong>Required evidence</strong> ·{' '}
                      {step.indispensable.join(' · ')}
                    </p>
                  )}
                  {!!step.accepted_alternatives?.length && (
                    <p>
                      <strong>Possible alternatives</strong> ·{' '}
                      {step.accepted_alternatives.join(' · ')}
                    </p>
                  )}
                  {step.time_role && step.time_role !== 'unspecified' && (
                    <p>
                      Dates refer to{' '}
                      {step.time_role === 'attribute'
                        ? 'a data field'
                        : step.time_role === 'event'
                          ? 'an event'
                          : step.time_role}
                      .
                    </p>
                  )}
                  <ol className="ml-4 list-decimal">
                    {step.probes?.map((probe, index) => (
                      <li key={index}>
                        {[
                          probe.term || 'All subjects',
                          probe.area,
                          ...probe.filters,
                          probe.years.some(Boolean)
                            ? (probe.years[0] || '…') +
                              '–' +
                              (probe.years[1] || '…')
                            : '',
                        ]
                          .filter(Boolean)
                          .join(' · ')}
                        {' — '}
                        {probe.hits?.toLocaleString() ?? 'Unknown'} catalog
                        hits, {probe.candidates} shortlisted
                      </li>
                    ))}
                  </ol>
                  {step.assessments?.length ? (
                    <RecordChecks checks={step.assessments} />
                  ) : null}
                </details>
              ) : (
                step.tried.length > 1 && (
                  <span> · Also tried {step.tried.slice(1).join(', ')}</span>
                )
              )}
            </li>
          ))}
        </ul>
      ) : null}
      {turn.compatibility?.length ? (
        <section aria-label="Using these sources together" className="my-3">
          <strong className="text-brand">Using these sources together</strong>
          <ul className="ml-5 list-disc">
            {turn.compatibility.map((check) => (
              <li key={check}>{check}</li>
            ))}
          </ul>
        </section>
      ) : null}
      {turn.method && (
        <p className="my-3">
          <strong className="text-brand">How to proceed</strong>
          <br />
          {turn.method}
        </p>
      )}
      {turn.external_sources?.length ? (
        <ul className="mt-4 space-y-4" aria-label="Outside the Geoportal">
          {turn.external_sources.map((source) => (
            <li key={source.url + source.detail}>
              <div className="text-sm text-gray-600">
                {source.retrieved
                  ? 'Retrieved from outside the Geoportal'
                  : 'Suggested research source'}
              </div>
              <a
                className="inline-flex items-start gap-1 font-semibold text-blue-700 underline"
                href={source.url}
                target="_blank"
                rel="noreferrer"
              >
                {source.title}
                <ArrowUpRight className="mt-1 shrink-0" size={15} aria-hidden />
                <span className="sr-only"> (opens in a new tab)</span>
              </a>
              <p className="mt-1">{source.detail}</p>
            </li>
          ))}
        </ul>
      ) : null}
      <Sources
        items={turn.citations}
        title={turn.related_url ? 'Broader leads' : 'Sources'}
      />
      <Sources
        items={turn.dictionary_matches}
        title="Experimental dictionary matches"
      />
      {(turn.status === 'answered' || !!turn.evidence_groups?.leads.length) && (
        <div className="gc-tools">
          {typeof navigator !== 'undefined' && navigator.clipboard && (
            <button
              onClick={copy}
              aria-label={copied ? 'Copied' : 'Copy answer'}
            >
              {copied ? <Check size={16} /> : <Clipboard size={16} />}
            </button>
          )}
          {[true, false].map((helpful) => (
            <button
              key={String(helpful)}
              aria-label={helpful ? 'Helpful' : 'Not helpful'}
              aria-pressed={rating === helpful}
              onClick={() => {
                if (rating === helpful) return;
                setRating(helpful);
                pushDataLayerEvent('conversation_feedback', { helpful });
              }}
            >
              {helpful ? <ThumbsUp size={16} /> : <ThumbsDown size={16} />}
            </button>
          ))}
          {rating !== null && <span>Thanks for your feedback</span>}
        </div>
      )}
    </div>
  );
}

export function GeoportalChat({
  results,
  total,
  scoped = false,
  unavailable = false,
}: {
  results: GeoDocument[];
  total?: number;
  scoped?: boolean;
  unavailable?: boolean;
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
      (key.startsWith('include_filters[') &&
        !key.startsWith('include_filters[geo]'))
  );
  function removeFilter(key: string, value: string) {
    const next = new URLSearchParams(params);
    next.delete(key, value);
    next.delete('research_set');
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
    fallback.delete('research_set');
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
          {unavailable && (
            <p role="status">
              The shortlist is unavailable or has expired. Repeat the question
              or return to keyword results.
            </p>
          )}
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
              <Reply turn={turn} />
            </article>
          ))}
          {attempt && (
            <article data-latest="true">
              <p className="gc-user bg-blue-50 text-gray-900">
                {attempt.message}
              </p>
              {pending && (
                <div className="gc-thinking" role="status">
                  <LoaderCircle
                    className="motion-safe:animate-spin"
                    size={18}
                    aria-hidden
                  />
                  {chat.progress?.checking
                    ? 'Checking outside sources'
                    : chat.progress?.count != null
                      ? 'Reviewing evidence'
                      : 'Searching the catalog'}
                  <span aria-hidden="true">…</span>
                </div>
              )}
              {pending && chat.progress?.count != null && (
                <div aria-live="polite">
                  <p>
                    {chat.progress.count.toLocaleString()} preliminary catalog
                    results
                  </p>
                  <ul>
                    {chat.progress.titles?.map((t, i) => (
                      <li key={i}>{t}</li>
                    ))}
                  </ul>
                </div>
              )}
              {pending && chat.progress?.checking && (
                <p>{chat.progress.answer}</p>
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
                      {k.endsWith('[start]')
                        ? 'From '
                        : k.endsWith('[end]')
                          ? 'Through '
                          : ''}
                      {v}
                      <X size={14} aria-hidden />
                    </button>
                  )
              )}
              <Link className="underline" to={'/search?' + catalogParams}>
                Edit filters
              </Link>
              {params.has('research_set') && (
                <button
                  type="button"
                  className="underline"
                  onClick={() =>
                    removeFilter('research_set', params.get('research_set')!)
                  }
                >
                  Return to keyword results
                </button>
              )}
            </div>
          )}
          {latest && !attempt && latest.suggestions.length > 0 && (
            <div className="gc-suggestions">
              {latest.suggestions.map((text, i) => (
                <button key={i} onClick={() => send(text)}>
                  {text}
                  <ChevronRight size={16} aria-hidden />
                </button>
              ))}
            </div>
          )}
        </div>
      </main>
      <footer className="gc-bottom">
        <div className="gc-composer">
          {selecting && (
            <div className="gc-select">
              <h2>Ask about specific results ({ids.length}/5)</h2>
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
              {ids.length > 1 && (
                <button
                  onClick={() =>
                    send(
                      'Compare the selected records by coverage, date, format and access.'
                    )
                  }
                  disabled={!!pending}
                >
                  <Columns2 size={16} />
                  Compare selected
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
                aria-label="Ask about specific results"
                title="Choose records to compare"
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
                  ? 'Ask about your selection…'
                  : latest
                    ? 'Ask a follow-up…'
                    : 'Message Geoportal…'
              }
            />
            {pending ? (
              <button
                type="button"
                aria-label="Stop response"
                className="gc-send bg-brand text-white"
                onClick={() => {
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
          Uses OpenAI. Omit personal details and check sources.
          <label className="flex justify-center items-center gap-1">
            <input
              type="checkbox"
              disabled={!!pending}
              checked={chat.allowExternal}
              onChange={(e) => chat.setAllowExternal(e.target.checked)}
            />
            Check official sites with topic, state and years when needed
          </label>
        </div>
        <span className="sr-only" aria-live="polite">
          {!attempt && latest ? latest.visual_answer || latest.answer : ''}
        </span>
      </footer>
    </div>
  );
}
