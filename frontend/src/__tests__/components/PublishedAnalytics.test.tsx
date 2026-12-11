import {
  mkdtemp,
  mkdir,
  writeFile,
  symlink,
  rename,
  rm,
} from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import {
  publishedSnapshot,
  publishedDownload,
} from '../../../app/lib/published-analytics.server';
import { analyticsSnapshot } from '../../../app/lib/analytics-data.server';
import { AnalyticsDataContext } from '../../components/analytics/AnalyticsData';
import { ReportingPeriodPicker } from '../../components/analytics/ReportingPeriodPicker';
import { selectedAnalyticsReport } from '../../config/analyticsReports';
import { reportingPeriods } from '../../config/analyticsPeriods';

it('switches the authenticated snapshot and period selector to a new disk generation', async () => {
  const root = await mkdtemp(path.join(tmpdir(), 'dashboard-test-'));
  vi.stubEnv('ANALYTICS_DASHBOARD_ROOT', root);
  try {
    expect(await publishedSnapshot()).toBe(analyticsSnapshot);
    for (const latest of ['2027-01', '2027-02']) {
      const dir = path.join(root, 'delivery', latest);
      await mkdir(path.join(dir, 'private-analytics-reports'), {
        recursive: true,
      });
      const manifest = {
        ...analyticsSnapshot.manifest,
        latest,
        periods: [
          ...analyticsSnapshot.manifest.periods,
          { id: latest, start: latest + '-01' },
        ],
      };
      await writeFile(
        path.join(dir, 'snapshot.json'),
        JSON.stringify({ manifest })
      );
      await writeFile(
        path.join(dir, 'private-analytics-reports', 'manifest.json'),
        JSON.stringify(manifest)
      );
      await symlink(dir, path.join(root, 'pending'));
      await rename(
        path.join(root, 'pending'),
        path.join(root, 'delivery', 'current')
      );
      const snapshot = await publishedSnapshot();
      expect(snapshot.manifest.latest).toBe(latest);
      expect(
        JSON.parse((await publishedDownload('manifest.json')).toString())
      ).toEqual(manifest);
      const periods = reportingPeriods(snapshot.manifest);
      const label = selectedAnalyticsReport(
        new URLSearchParams(),
        '/analytics',
        periods
      ).period;
      const view = render(
        <AnalyticsDataContext.Provider value={snapshot}>
          <ReportingPeriodPicker
            id="month"
            value={latest}
            onChange={() => {}}
          />
        </AnalyticsDataContext.Provider>
      );
      expect(screen.getByRole('option', { name: label })).toHaveValue(latest);
      view.unmount();
    }
  } finally {
    vi.unstubAllEnvs();
    await rm(root, { recursive: true, force: true });
  }
});
