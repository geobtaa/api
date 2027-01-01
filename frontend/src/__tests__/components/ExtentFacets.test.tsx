import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FacetList, type JsonApiFacet } from '../../components/FacetList';
import { SearchConstraints } from '../../components/search/SearchConstraints';

const setParams = vi.fn();
let params = new URLSearchParams();
vi.mock('react-router', async () => ({
  ...(await vi.importActual('react-router')),
  useSearchParams: () => [params, setParams],
}));
vi.mock('../../components/search/FacetMoreModal', () => ({
  FacetMoreModal: () => null,
}));

const facets: JsonApiFacet[] = [
  {
    type: 'facet',
    id: 'geo_extent',
    attributes: {
      label: 'Geographic extent',
      items: [
        ['county_wide', 3],
        ['statewide', 4],
      ],
    },
  },
  {
    type: 'facet',
    id: 'geo_extent_state',
    attributes: {
      label: 'Extent state',
      items: [
        { attributes: { value: 'pa-id', label: 'Pennsylvania', hits: 4 } },
      ],
    },
  },
];

beforeEach(() => {
  params = new URLSearchParams();
  setParams.mockClear();
});

describe('geographic extent facets', () => {
  it('adds a second category without removing the first and resets pagination', async () => {
    params.set('include_filters[geo_extent][]', 'statewide');
    params.set('page', '3');
    render(<FacetList facets={facets} />);
    expect(screen.getByText('Statewide in')).toBeInTheDocument();
    expect(screen.getByText(/Estimated from cataloged/)).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole('button', { name: /County-wide \(3\)/ })
    );
    const updated = setParams.mock.calls[0][0] as URLSearchParams;
    expect(updated.getAll('include_filters[geo_extent][]')).toEqual([
      'statewide',
      'county_wide',
    ]);
    expect(updated.has('page')).toBe(false);
  });

  it('restores the state selection by ID with a human-readable name', async () => {
    params.set('include_filters[geo_extent_state][]', 'pa-id');
    render(<FacetList facets={facets} />);
    await userEvent.click(
      screen.getByRole('button', { name: /Pennsylvania \(4\)/ })
    );
    expect(
      setParams.mock.calls[0][0].has('include_filters[geo_extent_state][]')
    ).toBe(false);
  });

  it('supports exclusions independently of inclusion', async () => {
    render(<FacetList facets={facets} />);
    await userEvent.click(
      screen.getByRole('button', {
        name: 'Exclude Geographic extent: Statewide',
      })
    );
    expect(
      setParams.mock.calls[0][0].getAll('exclude_filters[geo_extent][]')
    ).toEqual(['statewide']);
  });

  it('renders removable extent chips instead of hiding geo-prefixed filters', async () => {
    const remove = vi.fn();
    render(
      <SearchConstraints
        facets={[
          { field: 'geo_extent', value: 'statewide' },
          { field: 'geo_extent_state', value: 'pa-id' },
        ]}
        extentStateLabels={{ 'pa-id': 'Pennsylvania' }}
        onRemoveFacet={remove}
        onRemoveQuery={vi.fn()}
        onClearAll={vi.fn()}
      />
    );
    expect(
      screen.getByText('Geographic extent: Statewide')
    ).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole('button', { name: 'Extent state: Pennsylvania' })
    );
    expect(remove).toHaveBeenCalledWith({
      field: 'geo_extent_state',
      value: 'pa-id',
    });
  });

  it('stays hidden when the backend has not enabled the facets', () => {
    render(<FacetList facets={[]} />);
    expect(screen.queryByText('Geographic extent')).not.toBeInTheDocument();
  });
});
