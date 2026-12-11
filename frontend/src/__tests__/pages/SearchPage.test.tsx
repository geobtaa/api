import { render, screen, waitFor, act, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { HelmetProvider } from 'react-helmet-async';
import { SearchPage } from '../../pages/SearchPage';
import { ApiProvider } from '../../context/ApiContext';
import { DebugProvider } from '../../context/DebugContext';
import { fetchNominatimSearch, fetchSearchResults } from '../../services/api';
import { vi, describe, it, expect, beforeEach, afterEach } from 'vitest';
import type {
  GazetteerResponse,
  GeoDocument,
  JsonApiResponse,
} from '../../types/api';

vi.mock('../../services/analytics', () => ({
  scheduleAnalyticsBatch: vi.fn(),
  generateAnalyticsId: vi.fn(() => 'search_test_id'),
  serializeSearchParams: vi.fn(() => ({})),
}));

vi.mock('../../services/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../services/api')>();
  return {
    ...actual,
    fetchSearchResults: vi.fn(),
    fetchNominatimSearch: vi.fn(),
  };
});

// Mock child components to isolate SearchPage logic
vi.mock('../../components/search/GeospatialFilterMap', () => ({
  GeospatialFilterMap: () => <div data-testid="geo-filter-map">Geo Map</div>,
}));

vi.mock('../../components/search/ResourceClassFilterTabs', () => ({
  ResourceClassFilterTabs: () => (
    <div data-testid="resource-class-filter-tabs">Resource Class Tabs</div>
  ),
}));

vi.mock('../../components/SearchResults', () => ({
  SearchResults: ({ results }: { results: GeoDocument[] }) => (
    <div data-testid="search-results-list">
      {results.map((r) => (
        <div key={r.id}>List Result {r.attributes.ogm.dct_title_s}</div>
      ))}
    </div>
  ),
}));

vi.mock('../../components/search/GalleryView', () => ({
  GalleryView: ({
    results,
    currentPage,
    perPage,
  }: {
    results: GeoDocument[];
    currentPage: number;
    perPage: number;
  }) => (
    <div
      data-testid="gallery-view"
      data-current-page={currentPage}
      data-per-page={perPage}
    >
      {results.map((r) => (
        <div key={r.id}>Gallery Result {r.attributes.ogm.dct_title_s}</div>
      ))}
    </div>
  ),
}));

vi.mock('../../components/search/MapResultView', () => ({
  MapResultView: () => <div data-testid="map-result-view">Map Result View</div>,
}));

const mockResults: GeoDocument[] = Array.from({ length: 40 }, (_, i) => ({
  type: 'file',
  id: `result-${i + 1}`,
  attributes: {
    ogm: {
      dct_title_s: `Result ${i + 1}`,
      gbl_resourceClass_sm: ['Map'],
    },
    // Add other required fields if necessary
  },
  links: { self: '#' },
}));

const createMockApiResponse = (
  data: GeoDocument[],
  total = 100,
  page = 1
): JsonApiResponse => ({
  data,
  meta: {
    pages: {
      current_page: page,
      next_page: page + 1, // simplified
      prev_page: page > 1 ? page - 1 : null,
      total_pages: Math.ceil(total / 20),
      total_count: total,
    },
    totalCount: total,
    totalPages: Math.ceil(total / 20),
    perPage: 20,
  },
  links: { self: '', next: '', prev: '', first: '', last: '' },
  included: [],
});

const createMockGazetteerResponse = (): GazetteerResponse => ({
  jsonapi: { version: '1.1', profile: [] },
  links: { self: '' },
  meta: {
    totalCount: 0,
    totalPages: 0,
    currentPage: 1,
    perPage: 5,
    query: '',
    offset: 0,
    gazetteer: 'nominatim',
  },
  data: [],
});

const createMockResult = (id: string, title: string): GeoDocument => ({
  type: 'file',
  id,
  attributes: {
    ogm: {
      dct_title_s: title,
      gbl_resourceClass_sm: ['Map'],
    },
  },
  links: { self: '#' },
});

describe('SearchPage Logic', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(fetchSearchResults).mockReset();
    vi.mocked(fetchNominatimSearch).mockResolvedValue(
      createMockGazetteerResponse()
    );
    global.fetch = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ data: [] }),
    }) as unknown as typeof fetch;
    localStorage.clear();
    sessionStorage.clear();
    vi.spyOn(sessionStorage, 'getItem');
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  const renderWithRouter = (
    initialUrl = '/search',
    searchResults: JsonApiResponse | null = null,
    options?: {
      clientSearchEnabled?: boolean;
      isLoading?: boolean;
    }
  ) => {
    const routes = [
      {
        path: '/search',
        element: (
          <HelmetProvider>
            <ApiProvider>
              <DebugProvider>
                {/* MapProvider is guarded inside SearchPage, but we can wrap here too just in case context is needed outside */}
                <SearchPage
                  searchResults={searchResults}
                  isLoading={options?.isLoading ?? false}
                  clientSearchEnabled={options?.clientSearchEnabled}
                />
              </DebugProvider>
            </ApiProvider>
          </HelmetProvider>
        ),
      },
    ];

    const router = createMemoryRouter(routes, {
      initialEntries: [initialUrl],
    });

    const result = render(<RouterProvider router={router} />);
    return { ...result, router };
  };

  it('renders Gallery View when view=gallery param is present', async () => {
    const results = createMockApiResponse(mockResults.slice(0, 20));
    renderWithRouter('/search?view=gallery', results);

    expect(screen.getByTestId('gallery-view')).toBeInTheDocument();
    expect(screen.queryByTestId('search-results-list')).not.toBeInTheDocument();
  });

  it('does not mount the location map by default in gallery view', async () => {
    const results = createMockApiResponse(mockResults.slice(0, 20));
    renderWithRouter('/search?view=gallery', results);

    expect(screen.queryByTestId('geo-filter-map')).not.toBeInTheDocument();
  });

  it('mounts the location map by default in map view', async () => {
    const results = createMockApiResponse(mockResults.slice(0, 20));
    renderWithRouter('/search?view=map', results);

    expect(screen.getByTestId('geo-filter-map')).toBeInTheDocument();
  });

  it('shows zero-result help and suppresses the location map when no results are available', async () => {
    const results = createMockApiResponse([], 0);
    renderWithRouter('/search?q=grassland&view=map', results);

    expect(screen.queryByTestId('geo-filter-map')).not.toBeInTheDocument();
    expect(screen.queryByText(/Results 0-0 of 0/i)).not.toBeInTheDocument();
    expect(screen.getByText('No result locations to map.')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent(
      'No search results found'
    );
    expect(
      screen.getAllByRole('link', { name: /advanced search/i })[0]
    ).toHaveAttribute('href', expect.stringContaining('showAdvanced=true'));
    expect(
      await screen.findByText('No close keyword suggestions found.')
    ).toBeInTheDocument();
    expect(
      await screen.findByText('No matching geographic areas found.')
    ).toBeInTheDocument();
  });

  it('renders Map View by default', async () => {
    const results = createMockApiResponse(mockResults.slice(0, 20));
    renderWithRouter('/search', results);

    expect(screen.getByTestId('map-result-view')).toBeInTheDocument();
    expect(screen.queryByTestId('gallery-view')).not.toBeInTheDocument();
    expect(screen.getByTestId('map-results-column')).not.toHaveClass(
      'md:h-[calc(100vh-10rem)]',
      'md:overflow-y-auto'
    );
    expect(screen.getByTestId('map-results-map')).toHaveClass(
      'md:sticky',
      'md:top-40',
      'md:self-start',
      'h-[calc(100vh-10rem)]'
    );
  });

  it('keeps filters in a mobile drawer until toggled', async () => {
    const results = createMockApiResponse(mockResults.slice(0, 20));
    renderWithRouter('/search?view=list', results);

    const panel = document.getElementById('search-filters-panel');
    expect(panel).toHaveClass('hidden');

    const filtersButton = screen.getByRole('button', { name: /^filters$/i });
    expect(filtersButton).toHaveAttribute('aria-expanded', 'false');

    await act(async () => {
      filtersButton.click();
    });

    expect(filtersButton).toHaveAttribute('aria-expanded', 'true');
    expect(panel).toHaveClass('block');
    expect(panel).not.toHaveClass('hidden');

    await act(async () => {
      screen.getAllByRole('button', { name: /close filters/i })[0].click();
    });

    expect(filtersButton).toHaveAttribute('aria-expanded', 'false');
    expect(panel).toHaveClass('hidden');
  });

  it('lets the desktop filter rail scroll with the page', async () => {
    const results = createMockApiResponse(mockResults.slice(0, 20));
    renderWithRouter('/search?view=list', results);

    const panel = document.getElementById(
      'search-filters-panel'
    ) as HTMLElement;
    expect(panel).toHaveClass('z-50');
    expect(panel).toHaveClass('lg:z-10');
    expect(panel).toHaveClass('lg:top-40');
    expect(panel).not.toHaveClass('lg:top-24');
    expect(panel).toHaveClass('overflow-y-auto');
    expect(panel).toHaveClass('lg:overflow-visible');
    expect(panel).not.toHaveClass('lg:overflow-y-auto');
    expect(panel.className).not.toContain('lg:max-h-');
  });

  it('hides stale client results while a new query is loading', async () => {
    const mockFetchSearchResults = vi.mocked(fetchSearchResults);
    const oldResults = createMockApiResponse(
      [createMockResult('old-result', 'Old query result')],
      1,
      1
    );
    const newResults = createMockApiResponse(
      [createMockResult('new-result', 'North Dakota result')],
      1,
      1
    );
    let resolveNewSearch!: (value: JsonApiResponse) => void;

    mockFetchSearchResults
      .mockResolvedValueOnce(oldResults)
      .mockImplementationOnce(
        () =>
          new Promise<JsonApiResponse>((resolve) => {
            resolveNewSearch = resolve;
          })
      );

    const { router } = renderWithRouter('/search?q=old', null, {
      clientSearchEnabled: true,
    });

    expect(
      await screen.findByText('List Result Old query result')
    ).toBeInTheDocument();

    await act(async () => {
      await router.navigate('/search?q=North+Dakota');
    });

    await waitFor(() => {
      expect(mockFetchSearchResults).toHaveBeenCalledTimes(2);
    });
    expect(
      screen.queryByText('List Result Old query result')
    ).not.toBeInTheDocument();

    await act(async () => {
      resolveNewSearch(newResults);
    });

    expect(
      await screen.findByText('List Result North Dakota result')
    ).toBeInTheDocument();
  });

  it('loads an unfiltered gallery without showing a false zero-result state', async () => {
    let resolveSearch!: (value: JsonApiResponse) => void;
    vi.mocked(fetchSearchResults).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveSearch = resolve;
        })
    );
    renderWithRouter('/search?view=gallery&per_page=20', null, {
      clientSearchEnabled: true,
    });
    expect(screen.getByText('Searching…')).toBeInTheDocument();
    expect(screen.queryByText('No results found.')).not.toBeInTheDocument();
    await act(async () => {
      resolveSearch(
        createMockApiResponse(
          [createMockResult('all', 'All collections result')],
          100
        )
      );
    });
    expect(
      await screen.findByText('Gallery Result All collections result')
    ).toBeInTheDocument();
    expect(screen.queryByText('Loading facets...')).not.toBeInTheDocument();
    expect(screen.queryByText('Searching…')).not.toBeInTheDocument();
  });

  it('loads the full catalog after the final collection filter is removed', async () => {
    vi.mocked(fetchSearchResults)
      .mockResolvedValueOnce(
        createMockApiResponse(
          [createMockResult('filtered', 'Sanborn result')],
          1
        )
      )
      .mockResolvedValueOnce(
        createMockApiResponse(
          [createMockResult('all', 'All collections result')],
          100
        )
      );
    const { router } = renderWithRouter(
      '/search?include_filters[pcdm_memberOf_sm][]=sanborns&view=gallery&per_page=20',
      null,
      { clientSearchEnabled: true }
    );
    expect(
      await screen.findByText('Gallery Result Sanborn result')
    ).toBeInTheDocument();
    await act(async () => {
      screen
        .getByRole('button', { name: 'Collection records: sanborns' })
        .click();
    });
    expect(
      await screen.findByText('Gallery Result All collections result')
    ).toBeInTheDocument();
    expect(router.state.location.search).toBe('?view=gallery&per_page=20');
    expect(screen.queryByText('Loading facets...')).not.toBeInTheDocument();
  });

  it('loads client results for a bbox-only gallery URL', async () => {
    const mockFetchSearchResults = vi.mocked(fetchSearchResults);
    const results = createMockApiResponse(
      [createMockResult('bbox-result', 'Bbox result')],
      1,
      1
    );
    mockFetchSearchResults.mockResolvedValueOnce(results);

    const bboxOnlyUrl =
      '/search?include_filters%5Bgeo%5D%5Btype%5D=bbox' +
      '&include_filters%5Bgeo%5D%5Bfield%5D=dcat_bbox' +
      '&include_filters%5Bgeo%5D%5Brelation%5D=intersects' +
      '&include_filters%5Bgeo%5D%5Btop_left%5D%5Blat%5D=55.557474095314596' +
      '&include_filters%5Bgeo%5D%5Btop_left%5D%5Blon%5D=11.440001986920835' +
      '&include_filters%5Bgeo%5D%5Bbottom_right%5D%5Blat%5D=50.96285728506949' +
      '&include_filters%5Bgeo%5D%5Bbottom_right%5D%5Blon%5D=16.164123080670837' +
      '&view=gallery';

    renderWithRouter(bboxOnlyUrl, null, { clientSearchEnabled: true });

    expect(
      await screen.findByText('Gallery Result Bbox result')
    ).toBeInTheDocument();
    expect(screen.queryByText(/Searching/i)).not.toBeInTheDocument();
    expect(mockFetchSearchResults).toHaveBeenCalledTimes(1);
  });

  it('restores saved map view preference when URL has no view param', async () => {
    localStorage.setItem('b1g_view_preference', 'map');
    const results = createMockApiResponse(mockResults.slice(0, 20));
    renderWithRouter('/search?q=', results);

    await waitFor(() => {
      expect(screen.getByTestId('map-result-view')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('gallery-view')).not.toBeInTheDocument();
  });

  it('stops at the last accessible page while displaying the full match count', () => {
    const results = createMockApiResponse(mockResults.slice(0, 20), 14940, 500);
    results.meta.totalPages = 500;
    renderWithRouter('/search?view=map&page=500', results);
    const [pagination] = screen.getAllByRole('navigation', {
      name: 'Map results pagination',
    });
    expect(
      within(pagination).getByRole('button', { name: 'Next results page' })
    ).toBeDisabled();
    expect(
      within(pagination).getByRole('button', { name: 'Previous results page' })
    ).toBeEnabled();
  });

  it('shows compact pagination beside the results summary and the note on the map', async () => {
    const results = createMockApiResponse(mockResults.slice(0, 20), 21, 1);
    const { router } = renderWithRouter('/search?view=map', results);

    const map = screen.getByTestId('map-results-map');
    const note = screen.getByRole('complementary', {
      name: 'Map results note',
    });
    const resultsColumn = screen.getByTestId('map-results-column');
    const resultsSummary = screen.getByTestId('results-summary-row');
    const [pagination] = screen.getAllByRole('navigation', {
      name: 'Map results pagination',
    });

    expect(map).toContainElement(note);
    expect(note).toHaveTextContent(
      'This map shows the current page of search results'
    );
    expect(note.querySelector('.lucide-info')).toBeInTheDocument();
    expect(note).toHaveClass('lg:w-auto', 'lg:whitespace-nowrap');
    expect(resultsSummary).toContainElement(pagination);
    expect(pagination).toHaveClass('whitespace-nowrap');
    expect(resultsColumn).not.toContainElement(pagination);
    expect(note).not.toContainElement(pagination);
    expect(
      screen.getByRole('heading', { name: 'Results 1-20 of 21' })
    ).toBeInTheDocument();
    expect(screen.queryByText(/Page 1 of 2/i)).not.toBeInTheDocument();
    expect(
      within(pagination).getByRole('button', { name: 'Previous results page' })
    ).toBeDisabled();
    expect(pagination).toHaveTextContent('« Previous|1 - 20 of 21|Next »');
    expect(
      Array.from(pagination.querySelectorAll('strong')).map(
        (element) => element.textContent
      )
    ).toEqual(['1', '20', '21']);

    await act(async () => {
      within(pagination)
        .getByRole('button', { name: 'Next results page' })
        .click();
    });

    await waitFor(() => {
      expect(router.state.location.search).toContain('page=2');
    });
  });

  it('keeps the selected area and count when paging through overlapping results', async () => {
    const params = new URLSearchParams({
      view: 'map',
      geo_label: 'Wyano',
      'include_filters[geo][type]': 'bbox',
      'include_filters[geo][relation]': 'intersects',
      'include_filters[geo][top_left][lat]': '40.2172935',
      'include_filters[geo][top_left][lon]': '-79.7172644',
      'include_filters[geo][bottom_right][lat]': '40.1772935',
      'include_filters[geo][bottom_right][lon]': '-79.6772644',
    });
    const { router } = renderWithRouter(
      '/search?' + params,
      createMockApiResponse(mockResults, 861, 1)
    );
    const note = '861 results overlap the Wyano search area.';
    expect(screen.getByText(note)).toBeVisible();
    await act(async () =>
      screen.getAllByRole('button', { name: 'Next results page' })[0].click()
    );
    params.set('page', '2');
    expect(router.state.location.search).toBe('?' + params.toString());
    expect(screen.getByText(note)).toBeVisible();
  });

  it('describes within searches from coordinate-only links', () => {
    const params = new URLSearchParams({
      view: 'map',
      'include_filters[geo][type]': 'bbox',
      'include_filters[geo][relation]': 'within',
      'include_filters[geo][top_left][lat]': '40.2172935',
      'include_filters[geo][top_left][lon]': '-79.7172644',
      'include_filters[geo][bottom_right][lat]': '40.1772935',
      'include_filters[geo][bottom_right][lon]': '-79.6772644',
    });
    renderWithRouter(
      '/search?' + params,
      createMockApiResponse(mockResults, 1, 1)
    );
    expect(
      screen.getByText('1 result is within the search area.')
    ).toBeVisible();
  });

  it('does not announce zero map results while a search is loading', () => {
    renderWithRouter('/search?q=roads&view=map', null, { isLoading: true });

    expect(screen.getByText('Searching…')).toBeInTheDocument();
    expect(screen.queryByText(/Results 0-0 of 0/i)).not.toBeInTheDocument();
    expect(
      screen.queryByRole('navigation', { name: 'Map results pagination' })
    ).not.toBeInTheDocument();
  });

  it.each([
    ['list', 'List'],
    ['gallery', 'Gallery'],
    ['map', 'Map'],
  ])(
    'shows compact pagination beside the results summary in %s view',
    async (view, viewLabel) => {
      const results = createMockApiResponse(mockResults.slice(0, 20), 21, 1);
      const { router } = renderWithRouter(`/search?view=${view}`, results);

      const resultsSummary = screen.getByTestId('results-summary-row');
      const [pagination, bottomPagination] = screen.getAllByRole('navigation', {
        name: `${viewLabel} results pagination`,
      });

      expect(resultsSummary).toContainElement(pagination);
      expect(pagination).toHaveClass('whitespace-nowrap');
      expect(pagination).toHaveTextContent('« Previous|1 - 20 of 21|Next »');
      expect(
        within(pagination).getByRole('button', {
          name: 'Previous results page',
        })
      ).toBeDisabled();
      expect(
        screen.queryByRole('button', { name: 'Previous page' })
      ).not.toBeInTheDocument();

      expect(bottomPagination).toHaveTextContent(
        '« Previous|1 - 20 of 21|Next »'
      );
      expect(resultsSummary).not.toContainElement(bottomPagination);
      expect(
        within(bottomPagination).getByRole('button', {
          name: 'Previous results page',
        })
      ).toBeDisabled();
      await act(async () => {
        within(bottomPagination)
          .getByRole('button', { name: 'Next results page' })
          .click();
      });

      await waitFor(() => {
        expect(router.state.location.search).toContain('page=2');
      });
    }
  );

  it('restores saved gallery view preference when URL has no view param', async () => {
    localStorage.setItem('b1g_view_preference', 'gallery');
    const results = createMockApiResponse(mockResults.slice(0, 20));
    renderWithRouter('/search?q=', results);

    await waitFor(() => {
      expect(screen.getByTestId('gallery-view')).toBeInTheDocument();
    });
    expect(screen.queryByTestId('search-results-list')).not.toBeInTheDocument();
    expect(screen.queryByTestId('map-result-view')).not.toBeInTheDocument();
  });

  it('restores saved list view preference when URL has no view param', async () => {
    localStorage.setItem('b1g_view_preference', 'list');
    const results = createMockApiResponse(mockResults.slice(0, 20));
    renderWithRouter('/search?q=', results);

    await waitFor(() => {
      expect(screen.getByTestId('search-results-list')).toBeInTheDocument();
      expect(screen.queryByTestId('map-result-view')).not.toBeInTheDocument();
    });
    expect(screen.queryByTestId('gallery-view')).not.toBeInTheDocument();
  });

  it('preserves bbox filter when removing facet from search constraints', async () => {
    const bboxAndMapsUrl =
      '/search?q=&view=map' +
      '&include_filters%5Bgeo%5D%5Btype%5D=bbox' +
      '&include_filters%5Bgeo%5D%5Bfield%5D=dcat_bbox' +
      '&include_filters%5Bgeo%5D%5Btop_left%5D%5Blat%5D=41.28' +
      '&include_filters%5Bgeo%5D%5Btop_left%5D%5Blon%5D=-90.76' +
      '&include_filters%5Bgeo%5D%5Bbottom_right%5D%5Blat%5D=34.59' +
      '&include_filters%5Bgeo%5D%5Bbottom_right%5D%5Blon%5D=-82.28' +
      '&include_filters%5Bgbl_resourceClass_sm%5D%5B%5D=Maps';

    const results = createMockApiResponse(mockResults.slice(0, 20));
    const { router } = renderWithRouter(bboxAndMapsUrl, results);

    const mapsButton = screen.getByRole('button', {
      name: /Resource Class: Maps/i,
    });
    await act(async () => {
      mapsButton.click();
    });

    const params = new URLSearchParams(router.state.location.search);
    expect(params.get('include_filters[geo][type]')).toBe('bbox');
    expect(params.get('include_filters[geo][top_left][lat]')).toBe('41.28');
    expect(params.get('include_filters[geo][bottom_right][lat]')).toBe('34.59');
    expect(params.get('include_filters[gbl_resourceClass_sm][]')).toBeNull();
  });

  it('preserves a structured year range when removing another facet', async () => {
    const yearRangeAndFacetsUrl =
      '/search?q=&view=gallery' +
      '&include_filters%5Byear_range%5D%5Bstart%5D=1920' +
      '&include_filters%5Byear_range%5D%5Bend%5D=1929' +
      '&include_filters%5Bdcat_theme_sm%5D%5B%5D=Boundaries' +
      '&include_filters%5Bdct_publisher_sm%5D%5B%5D=Wisconsin+Historical+Society';

    const results = createMockApiResponse(mockResults.slice(0, 20));
    const { router } = renderWithRouter(yearRangeAndFacetsUrl, results);

    expect(
      screen.getByRole('button', { name: /Year Range: 1920 - 1929/i })
    ).toBeInTheDocument();

    await act(async () => {
      screen
        .getByRole('button', {
          name: /Publisher: Wisconsin Historical Society/i,
        })
        .click();
    });

    const params = new URLSearchParams(router.state.location.search);
    expect(params.get('include_filters[year_range][start]')).toBe('1920');
    expect(params.get('include_filters[year_range][end]')).toBe('1929');
    expect(params.getAll('include_filters[year_range][]')).toEqual([]);
    expect(params.getAll('include_filters[dcat_theme_sm][]')).toEqual([
      'Boundaries',
    ]);
    expect(params.get('include_filters[dct_publisher_sm][]')).toBeNull();

    await act(async () => {
      screen.getByRole('button', { name: /Theme: Boundaries/i }).click();
    });

    expect(
      screen.getByRole('button', { name: /Year Range: 1920 - 1929/i })
    ).toBeInTheDocument();
  });

  it('keeps an empty q param when Clear All is clicked', async () => {
    const filteredSearchUrl =
      '/search?q=' + '&include_filters%5Bgbl_resourceClass_sm%5D%5B%5D=Maps';

    const results = createMockApiResponse(mockResults.slice(0, 20));
    const { router } = renderWithRouter(filteredSearchUrl, results);

    await act(async () => {
      screen.getByRole('button', { name: /clear all/i }).click();
    });

    await waitFor(() => {
      expect(router.state.location.pathname).toBe('/search');
      expect(router.state.location.search).toBe('?q=');
    });
  });

  it('displays correct pagination text for initial gallery load', async () => {
    const results = createMockApiResponse(mockResults.slice(0, 20), 100, 1);
    renderWithRouter('/search?view=gallery', results);

    // Should show 1-20
    expect(screen.getByText(/Results 1-20 of 100/i)).toBeInTheDocument();
  });

  it('ignores stale gallery state and keeps Grid paginated', async () => {
    const storedState = {
      context: 'view=gallery',
      results: mockResults.slice(0, 40),
      startPage: 1,
    };
    sessionStorage.setItem('b1g_gallery_state', JSON.stringify(storedState));
    sessionStorage.setItem('b1g_gallery_restore_requested', '1');

    const serverResults = createMockApiResponse(
      mockResults.slice(0, 20),
      100,
      1
    );

    renderWithRouter('/search?view=gallery', serverResults);

    await waitFor(() => {
      expect(screen.getAllByText(/Gallery Result/)).toHaveLength(20);
    });

    expect(screen.getByText(/Results 1-20 of 100/i)).toBeInTheDocument();
    expect(
      screen.getAllByRole('button', { name: /next results page/i })
    ).toHaveLength(2);
  });
});
