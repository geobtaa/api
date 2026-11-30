import { MercatorCoordinate } from 'maplibre-gl';
import { PMTilesResource } from 'ogm-viewer/lib';
import {
  NEAR_GLOBAL_LONGITUDE_SPAN,
  validBounds,
  type Bounds,
} from './mapFraming';

export class PMTilesPreviewFrame extends PMTilesResource {
  async openingBounds(): Promise<Bounds | undefined> {
    const coverage = validBounds(await this.getReportedBounds());
    if (!coverage || coverage[2] - coverage[0] < NEAR_GLOBAL_LONGITUDE_SPAN) {
      return coverage;
    }

    // The viewer caches the header used to read the archive's coverage.
    const { centerLon, centerLat, centerZoom } = await this.getHeader();
    const [west, south, east, north] = coverage;
    const longitude = centerLon < west ? centerLon + 360 : centerLon;
    if (
      !Number.isFinite(centerLon) ||
      !Number.isFinite(centerLat) ||
      Math.abs(centerLon) > 180 ||
      Math.abs(centerLat) > 85.051129 ||
      longitude < west ||
      longitude > east ||
      centerLat < south ||
      centerLat > north ||
      (centerLon === 0 && centerLat === 0 && centerZoom === 0)
    )
      return coverage;

    // Fit a continental window to the available pixels. Symmetric Mercator
    // offsets keep the suggested latitude centered when MapLibre fits bounds.
    const y = MercatorCoordinate.fromLngLat([centerLon, centerLat]).y;
    const halfHeight = 1 / 10;
    const northY = Math.max(0, Math.min(1 - 2 * halfHeight, y - halfHeight));
    return [
      centerLon - 60,
      new MercatorCoordinate(0, northY + 2 * halfHeight).toLngLat().lat,
      centerLon + 60,
      new MercatorCoordinate(0, northY).toLngLat().lat,
    ];
  }
}
