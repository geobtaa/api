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

export interface Discovery {
  records: Array<{ id: string; title: string; url: string; reason: string }>;
  attempts: Array<{
    term: string;
    hits: number;
    filters: [string, string][];
  }>;
}

export interface SearchReply {
  discovery?: Discovery | null;
  research?: {
    areas?: Array<{ name: string; parent: string; kind: string }>;
    time_role?: string;
    needs?: Array<{
      term: string;
      first: number | null;
      last: number | null;
    }>;
    topic: string;
    place: string;
    years: string[];
    classes: string[];
    references: string[];
  } | null;
  status: 'empty' | 'keyword' | 'clarify' | 'results' | 'guidance';
  message?: string | null;
  search_url: string;
}

export async function readSearchReply(
  response: Response
): Promise<SearchReply> {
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
        if (event === 'event: error') throw new StreamError(item.detail);
        if (event === 'event: records') return item;
      }
      if (done) throw new Error('Incomplete catalog search');
    }
  } finally {
    await reader.cancel().catch(() => undefined);
  }
}
export class StreamError extends Error {}
