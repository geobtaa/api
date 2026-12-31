import { useState, useEffect } from 'react';
import { Link, useSearchParams } from 'react-router';
import { MessagesSquare, ArrowUp, ExternalLink } from 'lucide-react';
import { useConversation } from '../../context/ConversationContext';
import { pushDataLayerEvent } from '../../services/analytics';
import { supportsConversation, type Evidence } from '../../utils/conversation';
import type { GeoDocument } from '../../types/api';

const actionStyle =
  'rounded-lg border border-blue-200 bg-white px-3 py-1.5 text-sm font-medium text-blue-800 hover:bg-blue-50 focus-visible:ring-2 disabled:opacity-50';

function Sources({ items }: { items: Evidence[] }) {
  return (
    <ol className="my-3 grid gap-2 md:grid-cols-2">
      {items.map((source, index) => (
        <li
          key={index}
          className="rounded-lg border border-gray-200 bg-white p-3"
        >
          <Link
            to={source.url}
            className="font-medium text-blue-800 hover:underline"
            onClick={() => pushDataLayerEvent('conversation_source_open')}
          >
            [{index + 1}] {source.title}{' '}
            <ExternalLink aria-hidden className="inline h-3 w-3" />
          </Link>
          <details className="mt-1 text-sm text-gray-600">
            <summary className="cursor-pointer">Why this matched</summary>
            <blockquote className="mt-2 border-l-2 border-blue-200 pl-3">
              {source.excerpt}
            </blockquote>
          </details>
        </li>
      ))}
    </ol>
  );
}

export function ConversationPanel({ results }: { results: GeoDocument[] }) {
  const chat = useConversation();
  const [params] = useSearchParams();
  const [collapsed, setCollapsed] = useState(false);
  const pendingMessage = chat?.pending;
  useEffect(() => {
    if (pendingMessage) setCollapsed(false);
  }, [pendingMessage]);
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState('');
  const [selected, setSelected] = useState<string[]>([]);
  const [feedback, setFeedback] = useState<number | null>(null);
  if (!chat || !supportsConversation(params)) return null;
  const { turns, pending, failure, ask } = chat;
  const latest = turns.at(-1);
  const ids = results.filter((r) => selected.includes(r.id)).map((r) => r.id);
  const keywordParams = new URLSearchParams(failure?.params);
  if (failure) keywordParams.set('q', failure.message);
  const clear = () => {
    chat.reset();
    setCollapsed(false);
    setOpen(false);
    setDraft('');
    setSelected([]);
    setFeedback(null);
  };
  const send = (message: string) => {
    if (!message.trim() || pending) return;
    ask(message, ids);
    setDraft('');
    setFeedback(null);
    setSelected([]);
  };
  if (!latest && !failure && !pending && !open)
    return results.length ? (
      <button
        type="button"
        className={actionStyle + ' mb-3'}
        onClick={() => setOpen(true)}
      >
        Ask about these results
      </button>
    ) : null;
  return (
    <section
      aria-labelledby="ask-heading"
      className="mb-4 rounded-xl border border-blue-200 bg-white text-gray-900 shadow-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-blue-100 bg-blue-50 px-4 py-3 rounded-t-xl">
        <h2
          id="ask-heading"
          className="flex items-center gap-2 font-semibold text-brand"
        >
          <MessagesSquare aria-hidden size={20} />
          Ask the Geoportal{' '}
          <span className="rounded bg-white px-2 text-xs text-gray-600">
            Pilot
          </span>
        </h2>
        <button
          type="button"
          className="ml-auto text-sm font-medium text-blue-800 hover:underline"
          aria-expanded={!collapsed}
          aria-controls="conversation-body"
          onClick={() => setCollapsed(!collapsed)}
        >
          {collapsed ? 'Show' : 'Hide'}
        </button>
        <button
          type="button"
          className="text-sm font-medium text-blue-800 hover:underline"
          onClick={clear}
        >
          New conversation
        </button>
      </div>
      <div
        id="conversation-body"
        hidden={collapsed}
        className="mx-auto max-w-5xl space-y-3 p-4 [overflow-wrap:anywhere]"
      >
        {turns.length > 1 && (
          <details>
            <summary className="cursor-pointer text-sm text-gray-600">
              Earlier questions ({turns.length - 1})
            </summary>
            {turns.slice(0, -1).map((turn, index) => (
              <div key={index} className="my-3 border-b">
                <p className="font-medium">{turn.question}</p>
                <p className="whitespace-pre-line">{turn.answer}</p>
                <Sources items={turn.citations} />
              </div>
            ))}
          </details>
        )}
        <div aria-live="polite">
          {latest && (
            <>
              <p className="mb-2 font-semibold">{latest.question}</p>
              <div className="space-y-1 text-sm leading-relaxed">
                {latest.answer.split('\n').map((line, index) => {
                  const source = latest.citations[index];
                  return (
                    <p key={index}>
                      {source ? (
                        <>
                          <Link
                            to={source.url}
                            aria-label={
                              'Source ' + (index + 1) + ', ' + source.title
                            }
                            className="mr-2 inline-block min-w-6 rounded bg-blue-50 px-1 text-center font-semibold text-blue-800 hover:underline"
                            onClick={() =>
                              pushDataLayerEvent('conversation_source_open')
                            }
                          >
                            {index + 1}
                          </Link>
                          {line.replace(/ \[\d+\]$/, '')}
                        </>
                      ) : (
                        line
                      )}
                    </p>
                  );
                })}
              </div>
            </>
          )}
          {pending && (
            <div
              role="status"
              className="mt-3 flex flex-wrap items-center gap-3 text-sm text-gray-700"
            >
              <span className="font-medium">{pending.message}</span> Searching
              the catalog…{' '}
              <button className={actionStyle} onClick={chat.cancel}>
                Cancel
              </button>
            </div>
          )}
        </div>
        {latest && (
          <>
            {latest.citations.length > 2 ? (
              <details className="text-sm" key={latest.question}>
                <summary className="cursor-pointer font-medium text-blue-800">
                  View {latest.citations.length} sources and excerpts
                </summary>
                <Sources items={latest.citations} />
              </details>
            ) : (
              <Sources items={latest.citations} />
            )}
            {latest.dictionary_matches.length > 0 && (
              <>
                <h3 className="font-semibold">
                  Experimental dictionary matches
                </h3>
                <p className="text-sm text-gray-600">
                  Separate from catalog result counts.
                </p>
                <Sources items={latest.dictionary_matches} />
              </>
            )}
            <div className="flex flex-wrap items-center gap-2">
              {latest.suggestions.map((text, i) => (
                <button
                  key={i}
                  disabled={!!pending}
                  className={actionStyle}
                  onClick={() => send(text)}
                >
                  {text}
                </button>
              ))}
            </div>
            {latest.status === 'answered' && (
              <div className="flex items-center gap-3 text-xs text-gray-600">
                {feedback === turns.length ? (
                  'Thanks for your feedback.'
                ) : (
                  <>
                    Was this helpful?{' '}
                    {['Yes', 'No'].map((label) => (
                      <button
                        key={label}
                        className="underline"
                        onClick={() => {
                          setFeedback(turns.length);
                          pushDataLayerEvent('conversation_feedback', {
                            helpful: label === 'Yes',
                          });
                        }}
                      >
                        {label}
                      </button>
                    ))}
                  </>
                )}
              </div>
            )}
          </>
        )}
        {failure && (
          <div
            role="alert"
            className="flex flex-wrap items-center gap-3 text-sm text-red-800"
          >
            {failure.reason}
            <button className={actionStyle} onClick={chat.retry}>
              Retry
            </button>
            <Link
              to={'/search?' + keywordParams}
              onClick={clear}
              className="underline"
            >
              Search as keywords
            </Link>
          </div>
        )}
        {!!results.length && (
          <details className="text-sm">
            <summary className="cursor-pointer font-medium text-blue-800">
              Ask about specific results ({ids.length}/5)
            </summary>
            <div className="mt-2 grid max-h-48 gap-2 overflow-y-auto p-1">
              {results.map((r) => (
                <label key={r.id} className="flex items-start gap-2">
                  <input
                    type="checkbox"
                    className="mt-1"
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
                className={actionStyle}
                disabled={!!pending}
                onClick={() =>
                  send(
                    'Compare the selected records by coverage, date, format and access.'
                  )
                }
              >
                Compare selected
              </button>
            )}
          </details>
        )}
        <form
          className="flex items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            send(draft);
          }}
        >
          <input
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            className="min-w-0 flex-1 rounded-lg border border-gray-300 p-2.5 text-sm focus:ring-2"
            maxLength={1200}
            aria-label="Ask a follow-up"
            placeholder={
              ids.length
                ? 'Ask about your selection…'
                : 'Ask a follow-up or refine these results…'
            }
          />
          <button
            aria-label="Send question"
            disabled={!!pending || !draft.trim()}
            className="rounded-lg bg-brand p-2.5 text-white disabled:opacity-50"
          >
            <ArrowUp size={20} />
          </button>
        </form>
        <p className="text-xs text-gray-600">
          OpenAI uses your question, recent conversation and public catalog
          metadata. Verify answers against the linked records. Please omit
          personal details.
        </p>
      </div>
    </section>
  );
}
