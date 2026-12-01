import { Bot } from 'lucide-react';
import { AnalyticsTable } from './AnalyticsTable';
import { ReportPanelHeader } from './ReportPanelHeader';

export type CrawlerDay = {
  date: string;
  observedMinutes: number;
  resourceGets: number | null;
  crawlerGets: number | null;
};

const format = (value: number) => value.toLocaleString('en-US');

export function CrawlerTrafficReport({ days }: { days: CrawlerDay[] }) {
  const total = days.reduce((sum, row) => sum + (row.resourceGets ?? 0), 0);
  const crawlers = days.reduce((sum, row) => sum + (row.crawlerGets ?? 0), 0);
  const fullDays = days.filter((row) => row.observedMinutes === 1440).length;
  return (
    <article className="analytics-panel" data-nav-label="Crawler traffic">
      <ReportPanelHeader icon={Bot} title="Crawler traffic" />
      <p>
        {total > 0
          ? `Self-identified crawlers made ${format(crawlers)} of ${format(total)} observed resource-page GETs (${((100 * crawlers) / total).toFixed(1)}%).`
          : 'No resource-page GETs were observed in the available log coverage.'}{' '}
        Other requests can include browsers and unidentified automation.
      </p>
      <p>
        Log activity covered every minute on {fullDays} of {days.length} UTC
        days.
      </p>
      <AnalyticsTable label="Daily frontend resource-page GETs" pageSize={10}>
        <thead>
          <tr>
            <th>UTC date</th>
            <th>Crawler GETs</th>
            <th>Other GETs</th>
            <th>Observed minutes of 1,440</th>
          </tr>
        </thead>
        <tbody>
          {days.map((row) => (
            <tr key={row.date}>
              <td>{row.date}</td>
              <td>
                {row.crawlerGets === null
                  ? 'Unavailable'
                  : format(row.crawlerGets)}
              </td>
              <td>
                {row.resourceGets === null || row.crawlerGets === null
                  ? 'Unavailable'
                  : format(row.resourceGets - row.crawlerGets)}
              </td>
              <td>{format(row.observedMinutes)}</td>
            </tr>
          ))}
        </tbody>
      </AnalyticsTable>
    </article>
  );
}
