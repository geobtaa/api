import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import L from '../../../mapping/maplibre';
import type * as MapTypes from '../../../mapping/maplibre';
import OverlappingMarkerSpiderfier from '../../../mapping/spiderfier';
import {
  MapProvider,
  useMap as useMapContext,
} from '../../../context/MapContext';
import { MapResultView } from '../../../components/search/MapResultView.client';
import type { GeoDocument } from '../../../types/api';

interface MockOmsInstance {
  markers: MapTypes.Marker[];
  addMarker: ReturnType<typeof vi.fn>;
  addListener: ReturnType<typeof vi.fn>;
  removeListener: ReturnType<typeof vi.fn>;
  clearMarkers: ReturnType<typeof vi.fn>;
  unspiderfy: ReturnType<typeof vi.fn>;
}

const { mockOmsInstances } = vi.hoisted(() => ({
  mockOmsInstances: [] as MockOmsInstance[],
}));

const mockFlyToBounds = vi.fn();
const mockMap = {
  getContainer: () => document.body,
  native: { project: vi.fn(() => ({ x: 120, y: 60 })) },
  flyToBounds: mockFlyToBounds,
  openPopup: vi.fn(),
  addLayer: vi.fn(),
  removeLayer: vi.fn(),
  hasLayer: vi.fn().mockReturnValue(false),
  eachLayer: vi.fn(),
  on: vi.fn(),
  off: vi.fn(),
  latLngToLayerPoint: vi.fn((latLng: MapTypes.LatLng) =>
    L.point(latLng.lng * 100, latLng.lat * 100)
  ),
};

vi.mock('leaflet/dist/leaflet.css', () => ({}));
vi.mock('../../../mapping/react', () => ({
  MapContainer: ({
    children,
    gestureHandling,
    scrollWheelZoom,
  }: {
    children: React.ReactNode;
    gestureHandling?: boolean;
    scrollWheelZoom?: boolean;
  }) => (
    <div
      data-testid="map-container"
      data-gesture-handling={String(gestureHandling)}
      data-scroll-wheel-zoom={String(scrollWheelZoom)}
    >
      {children}
    </div>
  ),
  GeoJSON: () => null,
  useMap: () => mockMap,
}));

vi.mock('../../../mapping/spiderfier', () => ({
  default: vi.fn().mockImplementation(function OverlappingMarkerSpiderfier() {
    const instance = {
      markers: [] as MapTypes.Marker[],
      addMarker: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      clearMarkers: vi.fn(),
      destroy: vi.fn(),
      unspiderfy: vi.fn(),
    };
    instance.addMarker.mockImplementation((marker: MapTypes.Marker) => {
      instance.markers.push(marker);
      return instance;
    });
    mockOmsInstances.push(instance);
    return instance;
  }),
}));

vi.mock('../../../components/map/BasemapSwitcherControl', () => ({
  BasemapSwitcherControl: () => <div data-testid="basemap-switcher" />,
}));

const mockResultsWithCentroid: GeoDocument[] = [
  {
    id: 'res-1',
    type: 'document',
    attributes: {
      ogm: {
        id: 'res-1',
        dct_title_s: 'Result One',
        dcat_centroid: '42.36,-71.09',
      },
    },
  },
  {
    id: 'res-2',
    type: 'document',
    attributes: {
      ogm: {
        id: 'res-2',
        dct_title_s: 'Result Two',
        dcat_centroid: '40.71,-74.00',
      },
    },
  },
];

const mockOverlappingResults: GeoDocument[] = [
  mockResultsWithCentroid[0],
  {
    id: 'res-overlap',
    type: 'document',
    attributes: {
      ogm: {
        id: 'res-overlap',
        dct_title_s: 'Overlapping Result',
        dcat_centroid: '42.36,-71.09',
      },
    },
  },
];

// US locations (for refit-on-results-change test)
const mockResultsUS: GeoDocument[] = [
  {
    id: 'us-1',
    type: 'document',
    attributes: {
      ogm: {
        id: 'us-1',
        dct_title_s: 'US Result',
        dcat_centroid: '41.88,-87.62',
      },
    },
  },
];

// France/Europe locations (for refit-on-results-change test)
const mockResultsFrance: GeoDocument[] = [
  {
    id: 'fr-1',
    type: 'document',
    attributes: {
      ogm: {
        id: 'fr-1',
        dct_title_s: 'Paris Result',
        dcat_centroid: '48.85,2.35',
      },
    },
  },
];

const mockResultsWithGeometryOnly: GeoDocument[] = [
  {
    id: 'res-geom',
    type: 'document',
    attributes: {
      ogm: {
        id: 'res-geom',
        dct_title_s: 'Geometry Only',
      },
    },
    meta: {
      ui: {
        viewer: {
          geometry: {
            type: 'Point',
            coordinates: [-87.62, 41.88],
          },
        },
      },
    },
  },
];

const TestWrapper = ({ children }: { children: React.ReactNode }) => (
  <MemoryRouter>
    <MapProvider>{children}</MapProvider>
  </MemoryRouter>
);

function MapStateProbe() {
  const { hoveredResourceId, hoveredResourceSource, selectedResourceId } =
    useMapContext();
  return (
    <div
      data-testid="map-state"
      data-hovered-resource-id={hoveredResourceId ?? ''}
      data-hovered-resource-source={hoveredResourceSource ?? ''}
      data-selected-resource-id={selectedResourceId ?? ''}
    />
  );
}

function getOmsListener(
  oms: MockOmsInstance,
  eventName: string
): (marker: MapTypes.Marker) => void {
  const listener = oms.addListener.mock.calls.find(
    ([event]) => event === eventName
  )?.[1];
  if (typeof listener !== 'function') {
    throw new Error(`Missing ${eventName} listener`);
  }
  return listener as (marker: MapTypes.Marker) => void;
}

describe('MapResultView', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockOmsInstances.length = 0;
    mockFlyToBounds.mockClear();
    vi.spyOn(console, 'warn').mockImplementation(() => {});
  });

  describe('rendering', () => {
    it('renders map container with results', async () => {
      render(
        <TestWrapper>
          <MapResultView results={mockResultsWithCentroid} />
        </TestWrapper>
      );

      expect(await screen.findByTestId('map-container')).toBeInTheDocument();
      expect(await screen.findByTestId('basemap-switcher')).toBeInTheDocument();
    });

    it('enables command/control gesture handling for scroll zoom', async () => {
      render(
        <TestWrapper>
          <MapResultView results={mockResultsWithCentroid} />
        </TestWrapper>
      );

      const map = await screen.findByTestId('map-container');
      expect(map).toHaveAttribute('data-gesture-handling', 'true');
      expect(map).toHaveAttribute('data-scroll-wheel-zoom', 'true');
    });

    it('shows "No mappable results" when no pins', () => {
      render(
        <TestWrapper>
          <MapResultView
            results={[
              {
                id: 'no-geom',
                type: 'document',
                attributes: {
                  ogm: {
                    id: 'no-geom',
                    dct_title_s: 'No geometry',
                  },
                },
              },
            ]}
          />
        </TestWrapper>
      );

      expect(
        screen.getByText('No mappable results found in this page.')
      ).toBeInTheDocument();
    });

    it('renders numbered map pins with upright labels', async () => {
      render(
        <TestWrapper>
          <MapResultView
            results={mockResultsWithCentroid}
            resultStartIndex={11}
          />
        </TestWrapper>
      );

      await waitFor(() => {
        expect(mockOmsInstances[0]?.markers).toHaveLength(2);
      });

      const iconHtml = mockOmsInstances[0].markers[0].getElement()!.innerHTML;
      expect(iconHtml).toContain('>11.</span>');
      expect(iconHtml).toContain('rotate(-45deg)');
      expect(iconHtml).not.toContain('translateX(-50%) rotate(45deg)');
      expect(iconHtml).toContain('background: rgb(var(--color-primary));');
      expect(iconHtml).toContain('border: 2px solid #fff;');
      expect(iconHtml).not.toContain('#4f46e5');
      expect(mockOmsInstances[0].markers[0].options.title).toBe('Result 11');
    });

    it('uses the spiderfier defaults', async () => {
      render(
        <TestWrapper>
          <MapResultView results={mockResultsWithCentroid} />
        </TestWrapper>
      );

      await waitFor(() => {
        expect(mockOmsInstances[0]?.markers).toHaveLength(2);
      });

      expect(OverlappingMarkerSpiderfier).toHaveBeenCalledWith(mockMap);
      expect(mockOmsInstances[0].addListener).not.toHaveBeenCalledWith(
        'spiderfy',
        expect.any(Function)
      );
    });

    it('uses the governed active blue when a pin is highlighted', async () => {
      const { rerender } = render(
        <TestWrapper>
          <MapResultView results={mockResultsWithCentroid} />
        </TestWrapper>
      );

      await waitFor(() => {
        expect(mockOmsInstances[0]?.markers).toHaveLength(2);
      });

      const marker = mockOmsInstances[0].markers[0];
      const markerElement = document.createElement('div');
      const pinShape = document.createElement('span');
      pinShape.setAttribute('data-result-pin-shape', '');
      markerElement.append(pinShape);
      vi.spyOn(marker, 'getElement').mockReturnValue(markerElement);

      rerender(
        <TestWrapper>
          <MapResultView
            results={mockResultsWithCentroid}
            highlightedResourceId="res-1"
          />
        </TestWrapper>
      );

      await waitFor(() => {
        expect(pinShape.style.background).toBe('rgb(var(--color-active))');
        expect(pinShape.style.borderColor).toBe('rgb(var(--color-primary))');
      });
    });

    it('keeps the spiderfier stable while a marker is hovered and selected', async () => {
      render(
        <TestWrapper>
          <MapResultView results={mockResultsWithCentroid} />
          <MapStateProbe />
        </TestWrapper>
      );

      await waitFor(() => {
        expect(mockOmsInstances[0]?.markers).toHaveLength(2);
      });
      const oms = mockOmsInstances[0];
      const marker = oms.markers[0];
      const mapState = screen.getByTestId('map-state');

      act(() => marker.fire('mouseover'));
      expect(mapState).toHaveAttribute('data-hovered-resource-id', 'res-1');
      expect(mapState).toHaveAttribute('data-hovered-resource-source', 'map');

      const handleOmsClick = getOmsListener(oms, 'click');
      act(() => handleOmsClick(marker));
      expect(mapState).toHaveAttribute('data-selected-resource-id', 'res-1');
      expect(mockOmsInstances).toHaveLength(1);
      expect(oms.clearMarkers).not.toHaveBeenCalled();

      act(() => marker.fire('mouseout'));
      expect(mapState).toHaveAttribute('data-hovered-resource-id', 'res-1');
      expect(mapState).toHaveAttribute('data-hovered-resource-source', 'map');

      act(() => handleOmsClick(marker));
      expect(mapState).toHaveAttribute('data-selected-resource-id', '');
      expect(mapState).toHaveAttribute('data-hovered-resource-id', '');
      expect(mapState).toHaveAttribute('data-hovered-resource-source', '');
      expect(mockOmsInstances).toHaveLength(1);
      expect(oms.clearMarkers).not.toHaveBeenCalled();
    });

    it('delegates marker clicks to the spiderfier', async () => {
      render(
        <TestWrapper>
          <MapResultView results={mockOverlappingResults} />
          <MapStateProbe />
        </TestWrapper>
      );

      await waitFor(() => {
        expect(mockOmsInstances[0]?.markers).toHaveLength(2);
      });
      const marker = mockOmsInstances[0].markers[0];
      const mapState = screen.getByTestId('map-state');

      act(() => marker.fire('mouseover'));
      expect(mapState).toHaveAttribute('data-hovered-resource-id', 'res-1');
      expect(mapState).toHaveAttribute('data-hovered-resource-source', 'map');

      act(() => marker.fire('click'));
      expect(mapState).toHaveAttribute('data-selected-resource-id', '');

      const handleOmsClick = getOmsListener(mockOmsInstances[0], 'click');
      act(() => handleOmsClick(marker));
      expect(mapState).toHaveAttribute('data-selected-resource-id', 'res-1');
      expect(mockMap.openPopup).toHaveBeenCalledTimes(1);
    });

    it('accepts highlightedResourceId and highlightedGeometry', async () => {
      render(
        <TestWrapper>
          <MapResultView
            results={mockResultsWithCentroid}
            highlightedResourceId="res-1"
            highlightedGeometry='{"type":"Point","coordinates":[-71.09,42.36]}'
          />
        </TestWrapper>
      );

      expect(await screen.findByTestId('map-container')).toBeInTheDocument();
    });

    it('adds dashed extent overlay for MultiPolygon (same as resource view LocationMap)', async () => {
      const multiPolygonJson = JSON.stringify({
        type: 'MultiPolygon',
        coordinates: [
          [
            [
              [-75.6, 39.8],
              [-75.8, 39.7],
              [-80.5, 39.7],
              [-80.5, 42.3],
              [-75.6, 39.8],
            ],
          ],
        ],
      });
      render(
        <TestWrapper>
          <MapResultView
            results={mockResultsWithCentroid}
            highlightedResourceId="res-1"
            highlightedGeometry={multiPolygonJson}
          />
        </TestWrapper>
      );

      // HighlightOverlayController adds geoJSON layer + dashed rectangle for MultiPolygon
      await waitFor(() => {
        expect(mockMap.addLayer.mock.calls.length).toBeGreaterThanOrEqual(2);
      });
    });
  });

  describe('map refit on results change', () => {
    it.each([
      ['Wyano', 40.1972935, -79.6972644],
      ['Yukon', 40.2125709, -79.6828198],
    ] as const)(
      'keeps the %s filter visible when paging forward and back',
      (name, lat, lon) => {
        const area: [[number, number], [number, number]] = [
          [lat - 0.02, lon - 0.02],
          [lat + 0.02, lon + 0.02],
        ];
        const records: GeoDocument[] = [
          {
            id: 'county',
            type: 'document',
            attributes: {
              ogm: {
                id: 'county',
                dct_title_s: 'County map',
                dcat_centroid: '40.44,-80',
                dcat_bbox: '-81,39,-79,41',
              },
            },
          },
        ];
        const page = (start: number, highlight?: string) => (
          <TestWrapper>
            <MapResultView
              results={records}
              resultStartIndex={start}
              searchBounds={area}
              areaLabel={name + ' search area'}
              highlightedResourceId={highlight}
            />
          </TestWrapper>
        );
        const { rerender } = render(page(1));
        const fit = () => mockFlyToBounds.mock.lastCall?.[0].toArray();
        const original = L.latLngBounds(area).toArray();
        expect(fit()).toEqual(original);
        expect(screen.getByText(name + ' search area')).toBeVisible();
        const boundary = mockMap.addLayer.mock.calls[0][0];
        expect(boundary.getBounds().toArray()).toEqual(original);
        const remove = vi.spyOn(boundary, 'remove');

        rerender(page(21));
        expect(fit()).toEqual([
          [-80, lat - 0.02],
          [lon + 0.02, 40.44],
        ]);
        expect(boundary.getBounds().toArray()).toEqual(original);
        rerender(page(21, 'county'));
        expect(mockFlyToBounds).toHaveBeenCalledTimes(2);
        rerender(page(1));
        expect(fit()).toEqual(original);
        expect(remove).not.toHaveBeenCalled();

        rerender(
          <TestWrapper>
            <MapResultView results={records} />
          </TestWrapper>
        );
        expect(remove).toHaveBeenCalledOnce();
        expect(screen.queryByText(name + ' search area')).toBeNull();
        expect(fit()).toEqual([
          [-81, 39],
          [-79, 41],
        ]);
      }
    );

    it('refits map when search results change (e.g. facet filter applied)', async () => {
      const { rerender } = render(
        <TestWrapper>
          <MapResultView results={mockResultsFrance} />
        </TestWrapper>
      );

      await waitFor(() => {
        expect(mockFlyToBounds).toHaveBeenCalledTimes(1);
      });

      rerender(
        <TestWrapper>
          <MapResultView results={mockResultsUS} />
        </TestWrapper>
      );

      // Should refit again when results change
      await waitFor(() => {
        expect(mockFlyToBounds).toHaveBeenCalledTimes(2);
      });
    });
  });

  describe('centroid resolution', () => {
    it('renders pins for results with dcat_centroid', async () => {
      render(
        <TestWrapper>
          <MapResultView results={mockResultsWithCentroid} />
        </TestWrapper>
      );

      expect(await screen.findByTestId('map-container')).toBeInTheDocument();
      expect(screen.queryByText('No mappable results')).not.toBeInTheDocument();
    });

    it('renders pins for results with geometry fallback (no centroid)', async () => {
      render(
        <TestWrapper>
          <MapResultView results={mockResultsWithGeometryOnly} />
        </TestWrapper>
      );

      expect(await screen.findByTestId('map-container')).toBeInTheDocument();
      expect(screen.queryByText('No mappable results')).not.toBeInTheDocument();
    });
  });
});

vi.mock('../../../mapping/maplibre', async (importOriginal) => {
  const actual =
    await importOriginal<typeof import('../../../mapping/maplibre')>();
  const marker = (...args: Parameters<typeof actual.marker>) => {
    const m = actual.marker(...args);
    m.addTo = vi.fn(() => m);
    return m;
  };
  const geoJSON = (...args: Parameters<typeof actual.geoJSON>) => {
    const g = actual.geoJSON(...args);
    g.addTo = vi.fn((map) => {
      map.addLayer(g);
      return g;
    });
    return g;
  };
  const rectangle = (...args: Parameters<typeof actual.rectangle>) => {
    const r = actual.rectangle(...args);
    r.addTo = vi.fn((map) => {
      map.addLayer(r);
      return r;
    });
    return r;
  };
  return {
    ...actual,
    default: { ...actual.default, marker, geoJSON, rectangle },
  };
});
