import { render, screen, within } from '@testing-library/react';
import { expect, it } from 'vitest';
import { CrawlerTrafficReport } from '../../components/analytics/CrawlerTrafficReport';

it('separates declared crawler traffic and distinguishes missing coverage from zero', () => {
  render(
    <CrawlerTrafficReport
      days={[
        {
          date: '2026-12-01',
          observedMinutes: 1440,
          resourceGets: 100,
          crawlerGets: 62,
        },
        {
          date: '2026-12-02',
          observedMinutes: 30,
          resourceGets: 5,
          crawlerGets: 0,
        },
        {
          date: '2026-12-03',
          observedMinutes: 0,
          resourceGets: null,
          crawlerGets: null,
        },
      ]}
    />
  );
  expect(
    screen.getByText(/62 of 105 observed resource-page GETs \(59.0%\)/)
  ).toBeInTheDocument();
  expect(
    screen.getByText(/every minute on 1 of 3 UTC days/)
  ).toBeInTheDocument();
  const partial = screen.getByText('2026-12-02').closest('tr')!;
  expect(within(partial).getByText('0')).toBeInTheDocument();
  const missing = screen.getByText('2026-12-03').closest('tr')!;
  expect(within(missing).getAllByText('Unavailable')).toHaveLength(2);
});
