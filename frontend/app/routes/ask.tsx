import {
  redirect,
  useSearchParams,
  type LoaderFunctionArgs,
} from 'react-router';
import { canAsk } from '../lib/conversation.server';
import { useSearch } from '../../src/hooks/useSearch';
import { GeoportalChat } from '../../src/components/search/GeoportalChat';
import { supportsConversation } from '../../src/utils/conversation';

export async function loader({ request }: LoaderFunctionArgs) {
  const url = new URL(request.url);
  if (!supportsConversation(url.searchParams) || !(await canAsk(request))) {
    throw redirect('/search' + url.search);
  }
  return null;
}

export const meta = () => [
  { title: 'Ask the Geoportal · Big Ten Academic Alliance' },
  { name: 'robots', content: 'noindex' },
];

export default function Ask() {
  const [params] = useSearchParams();
  const scoped =
    !!params.get('q') ||
    Array.from(params.keys()).some((key) =>
      /^(?:include_filters|exclude_filters|fq)\[/.test(key)
    );
  const search = useSearch({ enabled: scoped });
  const results =
    search.resultsKey === params.toString() ? search.results : null;
  return (
    <GeoportalChat
      results={results?.data || []}
      total={results?.meta?.totalCount}
      scoped={scoped}
      unavailable={
        params.has('research_set') &&
        search.errorKey === params.toString() &&
        !!search.error
      }
    />
  );
}
