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
  readSearchReply,
  StreamError,
  type SearchReply,
} from '../utils/conversation';

interface Attempt {
  message: string;
  selected: string[];
  params: string;
}
interface Conversation {
  draft: string;
  setDraft: (text: string) => void;
  turns: Array<SearchReply & { question: string }>;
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
  const [restored, setRestored] = useState(false);
  const [draft, setDraft] = useState('');
  const [turns, setTurns] = useState<Conversation['turns']>([]);
  const [pending, setPending] = useState<Attempt | null>(null);
  const [failure, setFailure] = useState<Conversation['failure']>(null);
  const location = useLocation();
  const navigate = useNavigate();
  const storageKey = 'btaa.research.v5';
  useEffect(() => {
    if (!enabled) return;
    try {
      sessionStorage.removeItem('btaa.research.v3');
      sessionStorage.removeItem('btaa.research.v2');
      const previousSession = sessionStorage.getItem('btaa.research.v4');
      const raw = sessionStorage.getItem(storageKey);
      if (previousSession) {
        sessionStorage.removeItem('btaa.research.v4');
        if (!raw) setDraft(JSON.parse(previousSession).draft || '');
      }
      if (raw) {
        const saved = JSON.parse(raw);
        setDraft(saved.draft || '');
        setTurns(saved.turns || []);
      }
    } catch {
      /* Storage can be disabled. */
    }
    setRestored(true);
  }, [enabled]);
  useEffect(() => {
    if (!restored || !enabled) return;
    try {
      if (!draft && !turns.length) {
        sessionStorage.removeItem(storageKey);
        return;
      }
      const snapshot = { draft, turns: turns.slice(-30) };
      sessionStorage.setItem(storageKey, JSON.stringify(snapshot));
    } catch {
      /* Keep memory-only behavior in private browsing. */
    }
  }, [restored, enabled, draft, turns]);
  const previous = useRef(location.key);
  const active = useRef<AbortController | null>(null);
  const cancel = () => {
    active.current?.abort();
    active.current = null;
    setPending(null);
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
    let reason = 'Search failed. Try again or use keyword search.';
    try {
      const result = await fetch('/search/conversation', {
        method: 'POST',
        signal: controller.signal,
        headers,
        body: JSON.stringify({
          message: attempt.message,
          selected_ids: attempt.selected,
          research: turns.at(-1)?.research,
          mode: 'ask',
          search_params: attempt.params,
          history: turns.slice(-6).map(({ question, discovery }) => ({
            question,
            recommendation_ids: discovery?.records.map((item) => item.id),
          })),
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
      const reply = await readSearchReply(result);
      if (controller.signal.aborted) return;
      if (!reply.search_url.startsWith('/search?')) throw new Error();
      if (reply.status === 'keyword') {
        reset();
        void navigate(reply.search_url);
        return;
      }
      setTurns((previous) => [
        ...previous,
        { ...reply, question: attempt.message },
      ]);
      pushDataLayerEvent('conversation_turn', {
        outcome: reply.status,
        follow_up: turns.length > 0,
        comparison: attempt.selected.length > 0,
      });
      if (
        reply.status !== 'clarify' &&
        reply.status !== 'guidance' &&
        !attempt.selected.length
      )
        void navigate(reply.search_url.replace('/search?', '/ask?'), {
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
