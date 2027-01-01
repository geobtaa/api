export type SearchMode = 'auto' | 'ask' | 'keyword';

export function supportsConversation(params: URLSearchParams) {
  return (
    !params.has('adv_q') &&
    params.get('showAdvanced') !== 'true' &&
    (!params.get('search_field') ||
      params.get('search_field') === 'all_fields') &&
    !Array.from(params.keys()).some(
      (k) => k.includes('import_id') || k === 'include_non_public'
    )
  );
}

export function routeQuestion(
  value: string,
  mode: SearchMode,
  params: URLSearchParams
) {
  const q = value.trim();
  if (
    !q ||
    mode === 'keyword' ||
    !supportsConversation(params) ||
    /["“”]|(?:^|\s)(?:AND|OR|NOT)\b|^\S+:\S+|^(?=\S*\d)\S*[-_/]\S*$|^10\.\d+\/|^https?:\/\//.test(
      q
    )
  )
    return false;
  return (
    mode === 'ask' ||
    q.endsWith('?') ||
    /^(?:what|who|which|where|how|can|could|when|why|are there|do you|show me|find me|i need|i want|i['’]m|i am|help me)\b/i.test(
      q
    )
  );
}

export function conversationParams(source: URLSearchParams) {
  const params = new URLSearchParams();
  source.forEach((value, key) => {
    if (
      /^(include_filters|exclude_filters|fq)\[/.test(key) ||
      [
        'q',
        'sort',
        'research_set',
        'view',
        'geo_label',
        'ogm_repo[]',
        'search_field',
        'include_filter_operator',
      ].includes(key)
    )
      params.append(key, value);
  });
  return params;
}

export interface Evidence {
  preview?: string | null;
  id: string;
  title: string;
  field: string;
  excerpt: string;
  url: string;
}

export interface VisualMatch {
  id: string;
  url: string;
  title: string;
  period: string;
  preview: string;
  description: string;
}

export interface Answer {
  evidence_groups?: {
    recommendations: Evidence[];
    leads: Evidence[];
  } | null;
  compatibility?: string[];
  method?: string;
  steps?: Array<{
    topic: string;
    tried: string[];
    time_role?: string;
    gaps?: string[];
    indispensable?: string[];
    accepted_alternatives?: string[];
    assessments?: Array<{
      id: string;
      title: string;
      fit: 'supported' | 'partial' | 'rejected' | 'unchecked';
      origin: 'reviewer' | 'validation' | 'system';
      reason: string;
      detail: string;
      field?: string | null;
      excerpt?: string | null;
      semantic?: boolean;
      requirement?: string | null;
      material?: string | null;
      use?: string | null;
      rechecked_from?: string | null;
      fact?: 'date_conflict' | 'title_input' | null;
      evidence?: Array<{
        origin?: 'extraction' | 'catalog';
        kind: string;
        field: string;
        value: string;
        excerpt: string;
      }>;
      validation_issue?: string | null;
      limitation?: string | null;
      repair?: 'component' | 'wording' | null;
    }>;
    probes?: Array<{
      operation: string;
      term: string;
      hits: number | null;
      candidates: number;
      area: string;
      years: string[];
      filters: string[];
    }>;
    count: number;
    fit?: 'supported' | 'partial' | 'missing' | 'unchecked';
    sources?: string[];
  }>;
  research?: {
    goal?: string;
    areas?: Array<{ name: string; parent: string; kind: string }>;
    time_role?: string;
    pending?: string[];
    needs?: Array<{
      label: string;
      term: string;
      retries: string[];
      first: number | null;
      last: number | null;
    }>;
    topic: string;
    broader: string;
    visual: string;
    place: string;
    years: string[];
    classes: string[];
    references: string[];
  } | null;
  unavailable?: string[];
  catalog_total?: number | null;
  inspected_count?: number | null;
  supported_count?: number | null;
  external_sources?: Array<{
    title: string;
    url: string;
    detail: string;
    retrieved?: boolean;
  }>;
  related_url?: string | null;
  related_topic?: string;
  related_count?: number | null;
  total_count?: number | null;
  visual_answer?: string;
  visual_matches?: VisualMatch[];
  visual_query?: string;
  status: 'answered' | 'empty' | 'keyword' | 'clarify' | 'results' | 'guidance';
  answer: string;
  search_note?: string;
  search_url: string;
  suggestions: string[];
  citations: Evidence[];
  dictionary_matches: Evidence[];
}

export interface Progress {
  count?: number;
  titles?: string[];
  checking?: boolean;
  answer?: string;
  citations?: Evidence[];
}

export async function readAnswer(
  response: Response,
  onProgress: (value: Progress) => void
): Promise<Answer> {
  if (
    !response.headers?.get('content-type')?.includes('text/event-stream') ||
    !response.body
  )
    return response.json();
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    for (;;) {
      const { done, value } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      buffer = buffer.replaceAll('\r\n', '\n');
      const frames = buffer.split('\n\n');
      buffer = frames.pop() || '';
      for (const frame of frames) {
        const [event, data] = frame.split('\n');
        if (!data?.startsWith('data: ')) continue;
        const item = JSON.parse(data.slice(6));
        if (event === 'event: final') return item;
        if (event === 'event: error') throw new StreamError(item.detail);
        if (event === 'event: local') onProgress(item);
        if (event === 'event: checking')
          onProgress({ ...item, checking: true });
      }
      if (done) throw new Error('Incomplete research stream');
    }
  } finally {
    await reader.cancel().catch(() => undefined);
  }
}
export class StreamError extends Error {}
