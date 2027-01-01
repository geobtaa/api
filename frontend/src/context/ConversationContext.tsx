import {
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { useLocation, useNavigate } from 'react-router';
import { getVisitToken } from '../services/api';
import { pushDataLayerEvent } from '../services/analytics';
import {
  getTurnstileSessionToken,
  isTurnstileRequiredResponse,
  signalTurnstileRequired,
} from '../services/turnstile';
import {
  conversationParams,
  readAnswer,
  StreamError,
  type Progress,
  type Answer,
} from '../utils/conversation';

interface Attempt {
  message: string;
  selected: string[];
  params: string;
}
interface Conversation {
  progress: Progress | null;
  allowExternal: boolean;
  setAllowExternal: (value: boolean) => void;
  draft: string;
  setDraft: (text: string) => void;
  turns: Array<Answer & { question: string }>;
  pending: Attempt | null;
  failure: (Attempt & { reason: string }) | null;
  ask: (message: string, selected?: string[]) => void;
  reset: () => void;
  cancel: () => void;
  retry: () => void;
}

const Context = createContext<Conversation | null>(null);
// eslint-disable-next-line react-refresh/only-export-components
export function useConversation() {
  return useContext(Context);
}

export function ConversationProvider({
  enabled,
  children,
}: {
  enabled: boolean;
  children: ReactNode;
}) {
  const [progress, setProgress] = useState<Progress | null>(null);
  const [allowExternal, setAllowExternal] = useState(true);
  const [restored, setRestored] = useState(false);
  const [draft, setDraft] = useState('');
  const [turns, setTurns] = useState<Conversation['turns']>([]);
  const [pending, setPending] = useState<Attempt | null>(null);
  const [failure, setFailure] = useState<Conversation['failure']>(null);
  const location = useLocation();
  const navigate = useNavigate();
  const storageKey = 'btaa.research.v2';
  useEffect(() => {
    if (!enabled) return;
    try {
      const raw = sessionStorage.getItem(storageKey);
      if (raw) {
        const saved = JSON.parse(raw);
        setDraft(saved.draft || '');
        setTurns(saved.turns || []);
        setAllowExternal(saved.allowExternal !== false);
      }
    } catch {
      /* Storage can be disabled. */
    }
    setRestored(true);
  }, [enabled]);
  useEffect(() => {
    if (!restored || !enabled) return;
    try {
      if (!draft && !turns.length && allowExternal) {
        sessionStorage.removeItem(storageKey);
        return;
      }
      const snapshot = { draft, turns: turns.slice(-30), allowExternal };
      try {
        sessionStorage.setItem(storageKey, JSON.stringify(snapshot));
      } catch {
        sessionStorage.setItem(
          storageKey,
          JSON.stringify(snapshot, (key, value) =>
            key === 'preview' ? undefined : value
          )
        );
      }
    } catch {
      /* Keep memory-only behavior in private browsing. */
    }
  }, [restored, enabled, draft, turns, allowExternal]);
  const previous = useRef(location.key);
  const active = useRef<AbortController | null>(null);
  const cancel = () => {
    active.current?.abort();
    active.current = null;
    setPending(null);
    setProgress(null);
  };
  const reset = () => {
    cancel();
    setDraft('');
    setTurns([]);
    setFailure(null);
  };
  useEffect(() => () => active.current?.abort(), []);
  useEffect(() => {
    if (previous.current === location.key) return;
    previous.current = location.key;
    if (
      pending &&
      (location.pathname !== '/ask' ||
        conversationParams(new URLSearchParams(location.search)).toString() !==
          pending.params)
    )
      cancel();
  }, [location, pending]);

  async function submit(attempt: Attempt) {
    if (!enabled || !attempt.message.trim()) return;
    cancel();
    const controller = new AbortController();
    active.current = controller;
    setPending(attempt);
    setFailure(null);
    const headers = new Headers({
      'Content-Type': 'application/json',
      Accept: 'text/event-stream',
    });
    const token = getTurnstileSessionToken();
    const visit = getVisitToken();
    if (token) headers.set('X-Turnstile-Session', token);
    if (visit) headers.set('X-Visit-Token', visit);
    let reason =
      'Conversation is unavailable. Try again or use keyword search.';
    try {
      const result = await fetch('/search/conversation', {
        method: 'POST',
        signal: controller.signal,
        headers,
        body: JSON.stringify({
          message: attempt.message,
          selected_ids: attempt.selected,
          allow_external: allowExternal,
          research: turns.at(-1)?.research,
          mode: 'ask',
          search_params: attempt.params,
          history: turns
            .slice(-6)
            .map(
              ({
                question,
                answer,
                citations,
                evidence_groups,
                related_topic,
                visual_query,
                visual_answer,
                visual_matches,
              }) => ({
                visual_query,
                related_topic,
                citation_ids: citations.map((item) => item.id),
                recommendation_ids: evidence_groups?.recommendations.map(
                  (item) => item.id
                ),
                lead_ids: evidence_groups?.leads.map((item) => item.id),
                visual_ids: visual_matches?.map((item) => item.id),
                question,
                answer: [
                  visual_answer,
                  visual_matches?.map((v) => v.title).join(', '),
                  answer,
                  evidence_groups?.recommendations
                    .map((c) => c.title)
                    .join(', '),
                  evidence_groups?.leads
                    .map((c) => 'Research lead · ' + c.title)
                    .join(', '),
                ]
                  .filter(Boolean)
                  .join('\n')
                  .slice(0, 1200),
              })
            ),
        }),
      });
      if (isTurnstileRequiredResponse(result)) signalTurnstileRequired();
      if (!result.ok) {
        if (result.status === 429) {
          const failureBody = await result.json();
          reason =
            failureBody.errors?.[0]?.detail ||
            failureBody.detail ||
            'Pilot limit reached. Try keyword search.';
        }
        if (result.status === 422)
          reason = 'Shorten your question or remove unsupported filters.';
        throw new Error();
      }
      const answer = await readAnswer(result, (value) => {
        if (!controller.signal.aborted) setProgress(value);
      });
      if (controller.signal.aborted) return;
      if (!answer.search_url.startsWith('/search?')) throw new Error();
      if (answer.status === 'keyword') {
        reset();
        void navigate(answer.search_url);
        return;
      }
      setTurns((previous) => [
        ...previous,
        { ...answer, question: attempt.message },
      ]);
      pushDataLayerEvent('conversation_turn', {
        outcome: answer.status,
        follow_up: turns.length > 0,
        comparison: attempt.selected.length > 0,
      });
      if (
        answer.status !== 'clarify' &&
        answer.status !== 'guidance' &&
        !attempt.selected.length
      )
        void navigate(answer.search_url.replace('/search?', '/ask?'), {
          replace: true,
          preventScrollReset: true,
        });
    } catch (error) {
      if (error instanceof StreamError) reason = error.message;
      if (!controller.signal.aborted) setFailure({ ...attempt, reason });
    } finally {
      if (active.current === controller) {
        active.current = null;
        setPending(null);
        setProgress(null);
      }
    }
  }
  const ask = (message: string, selected: string[] = []) => {
    const params = conversationParams(new URLSearchParams(location.search));
    if (location.pathname !== '/ask') {
      if (location.pathname !== '/search') params.delete('q');
      void navigate('/ask?' + params);
    }
    void submit({
      message: message.trim(),
      params: params.toString(),
      selected,
    });
  };
  return (
    <Context.Provider
      value={
        enabled
          ? {
              progress,
              allowExternal,
              setAllowExternal,
              draft,
              setDraft,
              turns,
              pending,
              failure,
              ask,
              reset,
              cancel,
              retry: () => failure && void submit(failure),
            }
          : null
      }
    >
      {children}
    </Context.Provider>
  );
}
