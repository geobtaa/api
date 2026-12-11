import React, { useEffect, useMemo, useRef } from 'react';
import { createPortal } from 'react-dom';
import { MapContainer, useMap } from '../../mapping/react';

import type { GeoDocument } from '../../types/api';
import {
  geometryToLeafletFeatures,
  getBboxFromGeometry,
  getCentroidFromGeometry,
  getHoverGeometryForResult,
  type Bounds,
} from '../../utils/geometryUtils';
import L from '../../mapping/maplibre';
import type * as MapTypes from '../../mapping/maplibre';
import OverlappingMarkerSpiderfier from '../../mapping/spiderfier';
import { BasemapSwitcherControl } from '../map/BasemapSwitcherControl';
import { mapInteractionOptions } from '../../config/mapConfig';
import { useMap as useMapContext } from '../../context/MapContext';

export interface MapResultViewProps {
  searchBounds?: Bounds | null;
  areaLabel?: string;
  results: GeoDocument[];
  highlightedResourceId?: string | null;
  /** GeoJSON string of the hovered result's locn_geometry — displayed on hover without pan/zoom */
  highlightedGeometry?: string | null;
  /** 1-based index of the first result on this page (e.g. 1 for page 1, 11 for page 2 with 10 per page) */
  resultStartIndex?: number;
}

/** Parse dcat_centroid string (e.g. "39.5,-87.43" as lat,lon) to [lat, lon] for Leaflet, or null */
function parseCentroid(centroid: string | undefined): [number, number] | null {
  if (!centroid || typeof centroid !== 'string') return null;
  const parts = centroid.split(',').map((s) => parseFloat(s.trim()));
  if (parts.length < 2 || parts.some((n) => isNaN(n))) return null;
  // Fixtures use "lat,lon"; ensure valid range (latitude -90..90, longitude -180..180)
  const [a, b] = parts;
  if (Math.abs(a) <= 90 && Math.abs(b) <= 180) return [a, b];
  if (Math.abs(b) <= 90 && Math.abs(a) <= 180) return [b, a];
  return null;
}

/** Parse dcat_bbox to Leaflet bounds [[minLat, minLon], [maxLat, maxLon]]. */
function parseBbox(bbox: unknown): Bounds | null {
  if (!bbox || typeof bbox !== 'string') return null;
  const s = bbox.trim();

  // ENVELOPE(minX, maxX, maxY, minY)
  const envMatch = s.match(
    /ENVELOPE\s*\(\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*\)/i
  );
  if (envMatch) {
    const minx = parseFloat(envMatch[1]);
    const maxx = parseFloat(envMatch[2]);
    const maxy = parseFloat(envMatch[3]);
    const miny = parseFloat(envMatch[4]);
    if (!isNaN(minx + maxx + maxy + miny)) {
      return [
        [miny, minx],
        [maxy, maxx],
      ];
    }
  }

  // CSV: minX,minY,maxX,maxY
  const parts = s.split(',').map((p) => parseFloat(p.trim()));
  if (parts.length >= 4 && parts.every((n) => !isNaN(n))) {
    const [minx, miny, maxx, maxy] = parts;
    return [
      [miny, minx],
      [maxy, maxx],
    ];
  }

  return null;
}

/** Imperatively add/remove hover overlay layer with try-catch to prevent Leaflet crashes from bad geometry.
 * Matches LocationMap: polygons + dashed extent box for MultiPolygon. */
const HighlightOverlayController: React.FC<{
  highlightedGeometry: string | null;
  highlightedResourceId: string | null;
}> = ({ highlightedGeometry, highlightedResourceId }) => {
  const map = useMap();
  const geoJsonRef = useRef<MapTypes.GeoJSON | null>(null);
  const rectRef = useRef<MapTypes.Rectangle | null>(null);

  useEffect(() => {
    const removeLayers = () => {
      for (const ref of [geoJsonRef, rectRef]) {
        if (!ref.current) continue;
        try {
          if (
            typeof map?.hasLayer === 'function' &&
            map.hasLayer(ref.current)
          ) {
            map.removeLayer(ref.current);
          }
        } catch {
          // Ignore cleanup errors (e.g. in test mocks)
        }
        ref.current = null;
      }
    };

    removeLayers();

    if (!highlightedGeometry || typeof highlightedGeometry !== 'string') return;

    try {
      const parsed = JSON.parse(highlightedGeometry) as
        GeoJSON.Point | GeoJSON.Polygon | GeoJSON.MultiPolygon;
      const features = geometryToLeafletFeatures(parsed);
      if (features.length === 0) return;

      // Same Feature format as LocationMap; try-catch handles any Leaflet errors
      const geoJsonLayer = L.geoJSON(
        { type: 'FeatureCollection', features },
        {
          style: {
            color: '#f59e0b',
            weight: 3,
            opacity: 1,
            fillOpacity: 0.25,
            fillColor: '#f59e0b',
          },
          pointToLayer: (_feature, latlng) =>
            L.circleMarker(latlng, {
              radius: 8,
              color: '#f59e0b',
              weight: 3,
              opacity: 1,
              fillColor: '#f59e0b',
              fillOpacity: 0.4,
            }),
        }
      );
      geoJsonLayer.addTo(map);
      geoJsonRef.current = geoJsonLayer;

      // Add dashed extent box for MultiPolygon (same as LocationMap)
      if (parsed.type === 'MultiPolygon') {
        let minLat = Infinity,
          maxLat = -Infinity,
          minLon = Infinity,
          maxLon = -Infinity;
        parsed.coordinates.forEach((polygonRings) => {
          polygonRings.forEach((ring) => {
            ring.forEach((coord) => {
              const [lon, lat] = coord;
              minLat = Math.min(minLat, lat);
              maxLat = Math.max(maxLat, lat);
              minLon = Math.min(minLon, lon);
              maxLon = Math.max(maxLon, lon);
            });
          });
        });
        if (Number.isFinite(minLat)) {
          const bounds = L.latLngBounds(
            L.latLng(minLat, minLon),
            L.latLng(maxLat, maxLon)
          );
          const rect = L.rectangle(bounds, {
            color: '#f59e0b',
            weight: 2,
            opacity: 0.8,
            fillOpacity: 0,
            dashArray: '10, 5',
            className: 'multipolygon-extent',
          });
          rect.addTo(map);
          rectRef.current = rect;
        }
      }
    } catch {
      // Silently ignore parse or Leaflet errors from bad coordinates
    }

    return removeLayers;
  }, [map, highlightedGeometry, highlightedResourceId]);

  return null;
};

function SearchBoundary({ bounds, label }: { bounds: Bounds; label: string }) {
  const map = useMap();
  const labelRef = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    const rectangle = L.rectangle(bounds, {
      color: '#1e40af',
      weight: 3,
      opacity: 1,
      fillOpacity: 0.05,
    }).addTo(map);
    const [[, west], [north, east]] = bounds;
    const positionLabel = () => {
      const label = labelRef.current;
      if (!label) return;
      const { x, y } = map.native.project([(west + east) / 2, north]);
      // Keep the tag attached to small boxes near either edge of the map.
      const width = map.getContainer().clientWidth;
      const anchor = width ? Math.min(1, Math.max(0, x / width)) : 0.5;
      label.style.transform = `translate(${x}px, ${y}px) translate(${-100 * anchor}%, -100%)`;
    };
    positionLabel();
    map.on('move', positionLabel);
    return () => {
      map.off('move', positionLabel);
      rectangle.remove();
    };
  }, [map, bounds]);

  return createPortal(
    <span
      ref={labelRef}
      className="pointer-events-none absolute left-0 top-0 max-w-[45%] truncate rounded-t bg-blue-800 px-2 py-1 text-xs font-semibold text-white"
    >
      {label}
    </span>,
    map.getContainer()
  );
}

function MapInitialFitController({
  bounds,
}: {
  bounds: MapTypes.LatLngBounds;
}) {
  const map = useMap();

  useEffect(() => {
    if (bounds.isValid()) {
      map.flyToBounds(bounds, { padding: [50, 50], duration: 0.5 });
    }
  }, [bounds, map]);

  return null;
}

/** Create a numbered map pin icon with an upright result number. */
function createNumberedPinIcon(resultNumber: number): MapTypes.DivIcon {
  const size = 26;
  const label = `${resultNumber}.`;
  const textSize = label.length >= 4 ? 9 : label.length === 3 ? 10 : 11;
  const markerHeight = Math.round(size * 1.35);
  return L.divIcon({
    html: `<span style="
      position: relative;
      display: inline-block;
      width: ${size}px;
      height: ${markerHeight}px;
    ">
      <span style="
        position: absolute;
        left: 50%;
        top: 0;
        width: ${size}px;
        height: ${size}px;
        background: rgb(var(--color-primary));
        border: 2px solid #fff;
        border-radius: 50% 50% 50% 0;
        transform: translateX(-50%) rotate(-45deg);
        transform-origin: center center;
        box-shadow: 0 1px 3px rgba(0, 0, 0, 0.35);
      " data-result-pin-shape></span>
      <span style="
        position: absolute;
        left: 50%;
        top: ${Math.round(size * 0.22)}px;
        width: ${size - 4}px;
        height: ${Math.max(13, Math.round(size * 0.52))}px;
        display: flex;
        align-items: center;
        justify-content: center;
        background: transparent;
        transform: translateX(-50%);
        color: #fff;
        font-size: ${textSize}px;
        line-height: 1;
        font-weight: 700;
        font-family: Arial, sans-serif;
      " data-result-pin-label>${label}</span>
    </span>`,
    className: 'numbered-pin-icon',
    iconSize: [size, markerHeight],
    iconAnchor: [size / 2, markerHeight - 2],
    popupAnchor: [0, -Math.round(markerHeight * 0.85)],
  });
}

/** Entry for each marker so we can update icon/z-index on highlight */
interface MarkerEntry {
  marker: MapTypes.Marker;
  resourceId: string;
}

interface PinData {
  resource: GeoDocument;
  position: [number, number];
  resultNumber: number;
  hoverGeometry: string | null;
}

function updateMarkerPresentation(
  entry: MarkerEntry,
  highlightedResourceId: string | null
) {
  const isHighlighted = entry.resourceId === highlightedResourceId;
  const element = entry.marker.getElement();

  if (element) {
    const shape = element.querySelector<HTMLElement>('[data-result-pin-shape]');
    if (shape) {
      shape.style.background = isHighlighted
        ? 'rgb(var(--color-active))'
        : 'rgb(var(--color-primary))';
      shape.style.borderColor = isHighlighted
        ? 'rgb(var(--color-primary))'
        : '#fff';
    }
  }

  entry.marker.setZIndexOffset(isHighlighted ? 10000 : 0);
}

/** Renders numbered markers with OverlappingMarkerSpiderfier for overlapping pins */
const SpiderfiedMarkers: React.FC<{
  pins: PinData[];
  highlightedResourceId: string | null;
}> = ({ pins, highlightedResourceId }) => {
  const map = useMap();
  const {
    setHoveredResourceId,
    setHoveredResourceSource,
    setHoveredGeometry,
    selectedResourceId,
    setSelectedResourceId,
  } = useMapContext();
  const omsRef = useRef<InstanceType<
    typeof OverlappingMarkerSpiderfier
  > | null>(null);
  const entriesRef = useRef<MarkerEntry[]>([]);
  const markerDataRef = useRef<Map<MapTypes.Marker, PinData>>(new Map());
  const highlightedResourceIdRef = useRef(highlightedResourceId);
  highlightedResourceIdRef.current = highlightedResourceId;
  const selectedResourceIdRef = useRef(selectedResourceId);
  selectedResourceIdRef.current = selectedResourceId;

  useEffect(() => {
    if (!map) return;

    const oms = new OverlappingMarkerSpiderfier(map);
    omsRef.current = oms;

    const popup = L.popup();
    const handleMarkerClick = (
      marker: MapTypes.Marker & { _popupContent?: HTMLElement }
    ) => {
      const pin = markerDataRef.current.get(marker);
      if (!pin) return;

      if (marker._popupContent) {
        popup.setContent(marker._popupContent);
        popup.setLatLng(marker.getLatLng());
        map.openPopup(popup);
      }

      const nextSelected =
        selectedResourceIdRef.current === pin.resource.id
          ? null
          : pin.resource.id;
      selectedResourceIdRef.current = nextSelected;
      setSelectedResourceId(nextSelected);
      setHoveredResourceSource(nextSelected ? 'map' : null);
      setHoveredResourceId(nextSelected);
      setHoveredGeometry(nextSelected ? pin.hoverGeometry : null);
    };
    oms.addListener('click', handleMarkerClick);

    const refreshMarkerPresentations = () => {
      entriesRef.current.forEach((entry) =>
        updateMarkerPresentation(entry, highlightedResourceIdRef.current)
      );
    };
    oms.addListener('unspiderfy', refreshMarkerPresentations);

    return () => {
      oms.removeListener('click', handleMarkerClick);
      oms.removeListener('unspiderfy', refreshMarkerPresentations);
      oms.destroy();
      markerDataRef.current.clear();
      if (omsRef.current === oms) {
        omsRef.current = null;
      }
    };
  }, [
    map,
    setHoveredResourceId,
    setHoveredResourceSource,
    setHoveredGeometry,
    setSelectedResourceId,
  ]);

  useEffect(() => {
    const oms = omsRef.current;
    if (!map || !oms || pins.length === 0) {
      entriesRef.current = [];
      markerDataRef.current.clear();
      return;
    }

    const markerData = new Map<MapTypes.Marker, PinData>();
    markerDataRef.current = markerData;
    const entries: MarkerEntry[] = [];
    pins.forEach((p) => {
      const marker = L.marker(p.position, {
        icon: createNumberedPinIcon(p.resultNumber),
        title: `Result ${p.resultNumber}`,
      });
      markerData.set(marker, p);
      const container = document.createElement('div');
      container.className = 'text-xs min-w-[200px]';
      const resultLabel = document.createElement('span');
      resultLabel.className = 'text-slate-500 text-xs block mb-1';
      resultLabel.textContent = `Result ${p.resultNumber}`;

      const title = document.createElement('strong');
      title.className = 'block mb-1 text-sm';
      title.textContent = p.resource.attributes.ogm.dct_title_s || '(Untitled)';

      const idLabel = document.createElement('span');
      idLabel.className = 'text-slate-500 block mb-2';
      idLabel.textContent = p.resource.id;

      const detailsLink = document.createElement('a');
      detailsLink.href = `/resources/${encodeURIComponent(p.resource.id)}`;
      detailsLink.className =
        'text-indigo-600 hover:text-indigo-800 font-medium hover:underline';
      detailsLink.textContent = 'View Details';

      container.append(resultLabel, title, idLabel, detailsLink);
      (
        marker as MapTypes.Marker & { _popupContent?: HTMLElement }
      )._popupContent = container;

      marker.on('mouseover', () => {
        setHoveredResourceSource('map');
        setHoveredResourceId(p.resource.id);
        setHoveredGeometry(p.hoverGeometry);
      });

      marker.on('mouseout', () => {
        if (selectedResourceIdRef.current !== p.resource.id) {
          setHoveredResourceId(null);
          setHoveredResourceSource(null);
          setHoveredGeometry(null);
        }
      });
      marker.addTo(map);
      oms.addMarker(marker);
      entries.push({
        marker,
        resourceId: p.resource.id,
      });
    });
    entriesRef.current = entries;
    entries.forEach((entry) =>
      updateMarkerPresentation(entry, highlightedResourceIdRef.current)
    );

    return () => {
      oms.clearMarkers();
      entries.forEach((entry) => map.removeLayer(entry.marker));
      if (entriesRef.current === entries) {
        entriesRef.current = [];
      }
      if (markerDataRef.current === markerData) {
        markerDataRef.current.clear();
      }
    };
  }, [
    map,
    pins,
    setHoveredResourceId,
    setHoveredResourceSource,
    setHoveredGeometry,
    setSelectedResourceId,
  ]);

  // Update pin color and z-index without replacing the marker DOM under the pointer.
  useEffect(() => {
    const entries = entriesRef.current;
    if (entries.length === 0) return;

    entries.forEach((entry) =>
      updateMarkerPresentation(entry, highlightedResourceId)
    );
  }, [highlightedResourceId]);

  return null;
};

export const MapResultView: React.FC<MapResultViewProps> = ({
  results,
  highlightedResourceId,
  highlightedGeometry,
  resultStartIndex = 1,
  searchBounds,
  areaLabel = 'Search area',
}) => {
  // Pin each result at its centroid (or geometry-derived centroid when dcat_centroid missing)
  const pins = useMemo(
    () =>
      results
        .map((r, idx) => {
          const centroid =
            r.attributes?.ogm?.dcat_centroid ??
            r.attributes?.ogm?.dcat_centroid_original;
          let pos = parseCentroid(centroid);
          if (!pos) {
            const geom =
              r.meta?.ui?.viewer?.geometry ??
              r.attributes?.ogm?.locn_geometry ??
              r.attributes?.ogm?.locn_geometry_original;
            pos = getCentroidFromGeometry(geom ?? undefined) ?? null;
          }
          if (!pos) return null;
          return {
            resource: r,
            position: pos as [number, number],
            resultNumber: resultStartIndex + idx,
            hoverGeometry: getHoverGeometryForResult(r),
          };
        })
        .filter((f) => f !== null) as PinData[],
    [results, resultStartIndex]
  );

  const viewBounds = useMemo(() => {
    if (searchBounds) {
      const view = L.latLngBounds(searchBounds);
      // Page one opens on the selected place. Later pages may have all
      // their centers outside it, even though the records overlap the area.
      if (resultStartIndex > 1) {
        const center = view.getCenter().lng;
        for (const {
          position: [lat, lon],
        } of pins) {
          const nearestLon = lon + 360 * Math.round((center - lon) / 360);
          view.extend([lat, nearestLon]);
        }
      }
      return view;
    }

    // Without a location filter, show the full footprints of the results.
    const view = L.latLngBounds();
    for (const r of results) {
      const ogm = r.attributes?.ogm;
      let b = parseBbox(ogm?.dcat_bbox ?? ogm?.dcat_bbox_original);
      if (!b) {
        const geom =
          r.meta?.ui?.viewer?.geometry ??
          ogm?.locn_geometry ??
          ogm?.locn_geometry_original;
        b = getBboxFromGeometry(geom ?? undefined) ?? null;
      }
      if (!b) {
        const centroid = ogm?.dcat_centroid ?? ogm?.dcat_centroid_original;
        let pos = parseCentroid(centroid);
        if (!pos) {
          const geom =
            r.meta?.ui?.viewer?.geometry ??
            ogm?.locn_geometry ??
            ogm?.locn_geometry_original;
          pos = getCentroidFromGeometry(geom ?? undefined) ?? null;
        }
        if (pos) {
          const [lat, lon] = pos;
          const ε = 0.01;
          b = [
            [lat - ε, lon - ε],
            [lat + ε, lon + ε],
          ];
        }
      }
      if (
        b &&
        b[0][0] >= -90 &&
        b[1][0] <= 90 &&
        b[0][1] >= -180 &&
        b[1][1] <= 180
      ) {
        view.extend(b);
      }
    }
    return view;
  }, [results, pins, resultStartIndex, searchBounds]);

  if (pins.length === 0 && !searchBounds) {
    return (
      <div className="flex h-64 items-center justify-center text-slate-500 bg-gray-50 dark:bg-slate-900">
        No mappable results found in this page.
      </div>
    );
  }

  return (
    <div className="h-full min-h-0 w-full bg-slate-100 rounded-lg overflow-hidden relative z-0">
      <style>{`.numbered-pin-icon { background: transparent !important; border: none !important; }`}</style>
      <MapContainer
        collapsedAttribution
        center={[0, 0]}
        zoom={2}
        className="h-full w-full"
        {...mapInteractionOptions}
      >
        <BasemapSwitcherControl />

        {/* Numbered centroid pins with spiderfier for overlapping markers */}
        <SpiderfiedMarkers
          pins={pins}
          highlightedResourceId={highlightedResourceId ?? null}
        />

        {/* Hover overlay: show complex locn_geometry on hover — no pan/zoom (imperative + try-catch prevents Leaflet crash) */}
        <HighlightOverlayController
          highlightedGeometry={highlightedGeometry ?? null}
          highlightedResourceId={highlightedResourceId ?? null}
        />

        {searchBounds && (
          <SearchBoundary bounds={searchBounds} label={areaLabel} />
        )}
        <MapInitialFitController bounds={viewBounds} />
      </MapContainer>
    </div>
  );
};
