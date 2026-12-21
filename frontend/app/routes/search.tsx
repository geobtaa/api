import type { LoaderFunctionArgs, MetaFunction } from 'react-router';
import {
  data,
  redirect,
  useLoaderData,
  useNavigation,
  type HeadersFunction,
} from 'react-router';
import { importSearchHeaders } from '../lib/search-engine-indexing.server';
import { SearchPage } from '../../src/pages/SearchPage';
import { useEffect } from 'react';
import { useApi } from '../../src/context/ApiContext';
import { getThemeConfigFromRequest } from '../lib/theme.server';
import { buildSeoMeta } from '../../src/config/seo';
import { SEARCH_RESULTS_PER_PAGE } from '../../src/constants/search';
import { buildSearchPageTitleFromUrl } from '../../src/utils/searchPageTitle';

/**
 * Loader function for the search page shell.
 *
 * Search result data is fetched after hydration through /search/results, which
 * keeps the server-only API key in the BFF while avoiding blocking SSR on
 * facet-heavy API responses.
 */
export const headers: HeadersFunction = ({ loaderHeaders }) => loaderHeaders;

export async function loader({ request }: LoaderFunctionArgs) {
  const url = new URL(request.url);
  // Normalize direct import links and legacy GEOMG links before search hydration.
  const aliases = [
    'import_id',
    'f[b1g_geom_import_id_ssi][]',
    'f[b1g_geom_import_id_ssi]',
  ];
  if (aliases.some((key) => url.searchParams.has(key))) {
    for (const key of aliases) {
      for (const value of url.searchParams.getAll(key)) {
        if (value.trim())
          url.searchParams.append('include_filters[import_id][]', value.trim());
      }
      url.searchParams.delete(key);
    }
    throw redirect(url.pathname + url.search, {
      headers: importSearchHeaders(url.searchParams),
    });
  }
  const apiParams = new URLSearchParams(url.searchParams);
  const query = url.searchParams.get('q') || '';

  // Ensure required defaults for the API request.
  apiParams.set('format', 'json');
  apiParams.set('per_page', String(SEARCH_RESULTS_PER_PAGE));
  apiParams.set('search_field', apiParams.get('search_field') || 'all_fields');

  // For accurate "Last API Request" display, mirror theme default params in the URL we report.
  const theme = getThemeConfigFromRequest(request);
  (theme.api?.default_query_params || []).forEach((param) => {
    const parsed = new URLSearchParams(param);
    parsed.forEach((value, key) => {
      const existing = apiParams.getAll(key);
      if (existing.includes(value)) return;
      apiParams.append(key, value);
    });
  });

  const searchPath = `/search?${apiParams.toString()}`;

  // Provide a browser-usable URL for "Last API Request" (same-origin /api/v1).
  const lastApiUrl = `/api/v1${searchPath}`;
  return data(
    {
      searchResults: null,
      lastApiUrl,
      clientSearchEnabled: true,
      query,
      currentUrl: url.href,
    },
    { headers: importSearchHeaders(url.searchParams) }
  );
}

export const meta: MetaFunction<typeof loader> = ({ data }) =>
  buildSeoMeta({
    title: data?.currentUrl
      ? buildSearchPageTitleFromUrl(data.currentUrl)
      : data?.query
        ? `Search: ${data.query}`
        : 'Search Results',
    description:
      'Search existing resources in the Big Ten Academic Alliance Geoportal.',
    url: data?.currentUrl,
  });

/**
 * Search page component.
 * Uses the loader for the shell and browser-side /search/results for data.
 */
export default function Search() {
  const { searchResults, lastApiUrl, clientSearchEnabled } =
    useLoaderData<typeof loader>();
  const navigation = useNavigation();
  const isLoading = navigation.state !== 'idle';
  const { setLastApiUrl } = useApi();

  // Keep footer's "Last API Request" in sync before the browser data fetch completes.
  useEffect(() => {
    if (lastApiUrl) setLastApiUrl(lastApiUrl);
  }, [lastApiUrl, setLastApiUrl]);

  return (
    <SearchPage
      searchResults={searchResults}
      isLoading={isLoading}
      clientSearchEnabled={clientSearchEnabled}
    />
  );
}
