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
import { conversationParams, type Answer } from '../utils/conversation';

interface Attempt {
  message: string;
  selected: string[];
  params: string;
}
interface Conversation {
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
  const [turns, setTurns] = useState<Conversation['turns']>([]);
  const [pending, setPending] = useState<Attempt | null>(null);
  const [failure, setFailure] = useState<Conversation['failure']>(null);
  const location = useLocation();
  const navigate = useNavigate();
  const previous = useRef(location.key);
  const active = useRef<AbortController | null>(null);
  const cancel = () => {
    active.current?.abort();
    active.current = null;
    setPending(null);
  };
  const reset = () => {
    cancel();
    setTurns([]);
    setFailure(null);
  };
  useEffect(() => () => active.current?.abort(), []);
  useEffect(() => {
    if (previous.current === location.key) return;
    previous.current = location.key;
    if (
      pending &&
      (location.pathname !== '/search' ||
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
    const headers = new Headers({ 'Content-Type': 'application/json' });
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
          mode: 'ask',
          search_params: attempt.params,
          history: turns
            .slice(-6)
            .map(({ question, answer, visual_query }) => ({
              visual_query,
              question,
              answer: answer.slice(0, 1200),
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
      const answer: Answer = await result.json();
      if (controller.signal.aborted) return;
      if (!answer.search_url.startsWith('/search?')) throw new Error();
      if (answer.status === 'keyword') {
        reset();
        void navigate(answer.search_url);
        return;
      }
      setTurns((previous) =>
        [...previous, { ...answer, question: attempt.message }].slice(-6)
      );
      pushDataLayerEvent('conversation_turn', {
        outcome: answer.status,
        follow_up: turns.length > 0,
        comparison: attempt.selected.length > 0,
      });
      if (answer.status !== 'clarify' && !attempt.selected.length)
        void navigate(answer.search_url);
    } catch {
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
    if (location.pathname !== '/search') {
      params.delete('q');
      void navigate('/search?' + params);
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
