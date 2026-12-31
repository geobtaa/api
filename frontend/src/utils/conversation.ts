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
  external_sources?: Array<{ title: string; url: string; detail: string }>;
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
