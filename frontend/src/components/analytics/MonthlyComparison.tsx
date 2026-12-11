import { useAnalyticsData, useReportingPeriods } from './AnalyticsData';
import { chartTheme } from './chartTheme';
import { monthLabel } from '../../config/analyticsPeriods';

import { AnalyticsTable } from './AnalyticsTable';
import { Activity, BarChart3 } from 'lucide-react';
import { ReportPanelHeader } from './ReportPanelHeader';
import { useState } from 'react';
import {
  CartesianGrid,
  Area,
  AreaChart,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';

import { comparisonChange } from '../../utils/analyticsComparison';

const number = new Intl.NumberFormat('en-US');
const summaryMetrics = [
  ['requests', 'API requests'],
  ['searches', 'Searches'],
  ['impressions', 'Search appearances'],
  ['events', 'Tracked interactions'],
  ['resourceViews', 'Resource views'],
  ['resultClicks', 'Result clicks'],
  ['downloadClicks', 'Download clicks'],
  ['uniqueEngagedVisits', 'Visits with recorded activity'],
  ['zeroResultSearches', 'Searches without results'],
  ['serverErrors', 'Server errors'],
  ['medianResponseMs', 'Median response time (ms)'],
  ['p95ResponseMs', '95th percentile response time (ms)'],
] as const;
const dailyMetrics = {
  events: 'Tracked interactions',
  searches: 'Searches',
  requests: 'API requests',
};
export function MonthlyComparison() {
  const analytics = useAnalyticsData();
  const { publishedMonths } = useReportingPeriods();
  const monthlySnapshots = analytics['september2026'].monthlySnapshots;
  const JULY_2026_SUMMARY = analytics['july2026'].JULY_2026_SUMMARY;
  const julyDailyActivity = analytics['july2026'].dailyActivity;
  const AUGUST_2026_SUMMARY = analytics['august2026'].AUGUST_2026_SUMMARY;
  const augustDailyActivity = analytics['august2026'].augustDailyActivity;

  const [monthlyMetric, setMonthlyMetric] =
    useState<keyof typeof dailyMetrics>('events');
  const [basis, setBasis] = useState<'total' | 'average'>('total');
  const [dailyMetric, setDailyMetric] =
    useState<keyof typeof dailyMetrics>('events');
  const months = publishedMonths.map((period) => ({
    period,
    label: monthLabel(period),
    short: monthLabel(period).replace(/ \d{4}$/, ''),
    ...(period === '2026-07'
      ? { summary: JULY_2026_SUMMARY, dailyActivity: julyDailyActivity }
      : period === '2026-08'
        ? { summary: AUGUST_2026_SUMMARY, dailyActivity: augustDailyActivity }
        : monthlySnapshots[period]),
  }));
  const monthlyValues = months.map((m) => ({
    ...m,
    value:
      m.summary[monthlyMetric] /
      (basis === 'average' ? m.dailyActivity.length : 1),
  }));
  const monthlyMax = Math.max(...monthlyValues.map((m) => m.value), 1);
  const displayMonthly = (value: number) =>
    new Intl.NumberFormat('en-US', {
      maximumFractionDigits: basis === 'average' ? 1 : 0,
    }).format(value);
  const latest = months.at(-1)!;
  const previous = months.at(-2)!;
  const monthNames = new Intl.ListFormat('en-US').format(
    months.map((m) => m.short)
  );
  const dailyData = Array.from(
    { length: Math.max(...months.map((m) => m.dailyActivity.length)) },
    (_, index) => ({
      day: index + 1,
      ...Object.fromEntries(
        months.map((m) => [
          m.period,
          m.dailyActivity[index]?.[dailyMetric] ?? null,
        ])
      ),
    })
  ) as Array<Record<string, number | null> & { day: number }>;

  return (
    <section
      id="comparison"
      className="analytics-section"
      aria-label="Monthly comparison"
    >
      <div className="analytics-panel analytics-comparison-panel analytics-monthly-lead">
        <ReportPanelHeader title="Monthly activity" icon={BarChart3}>
          <label>
            Metric{' '}
            <select
              value={monthlyMetric}
              onChange={(event) =>
                setMonthlyMetric(
                  event.target.value as keyof typeof dailyMetrics
                )
              }
            >
              {Object.entries(dailyMetrics).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label>
            Compare{' '}
            <select
              value={basis}
              onChange={(event) => setBasis(event.target.value as typeof basis)}
            >
              <option value="total">Monthly totals</option>
              <option value="average">Daily averages</option>
            </select>
          </label>
        </ReportPanelHeader>
        <p className="analytics-comparison-note">
          {dailyMetrics[monthlyMetric]} ·{' '}
          {basis === 'average'
            ? 'Average per calendar day, including days with no activity.'
            : 'Total recorded activity in each month.'}{' '}
          Bars start at zero and share one scale.
        </p>
        <figure
          className="analytics-month-bars"
          aria-label={`${dailyMetrics[monthlyMetric]} monthly ${basis === 'average' ? 'daily averages' : 'totals'}`}
        >
          {monthlyValues.map((m, index) => (
            <div className="analytics-month-bar-row" key={m.period}>
              <div className="analytics-month-bar-label">
                <strong>{m.label}</strong>
                <span>{m.dailyActivity.length} days</span>
              </div>
              <div className="analytics-month-bar-track" aria-hidden="true">
                <div
                  style={{
                    width: `${(m.value / monthlyMax) * 100}%`,
                    background: ['#6d28d9', '#0f766e', '#2563eb', '#b45309'][
                      index % 4
                    ],
                  }}
                />
              </div>
              <div className="analytics-month-bar-value">
                <strong>{displayMonthly(m.value)}</strong>
                <span>
                  {index
                    ? `${comparisonChange(monthlyValues[index - 1].value, m.value)} vs ${monthlyValues[index - 1].short}`
                    : 'First published month'}
                </span>
              </div>
            </div>
          ))}
          <figcaption>
            Changes compare each month with the preceding published month.
            Increases and decreases describe activity, not performance quality.
          </figcaption>
        </figure>
      </div>
      <div className="analytics-panel analytics-comparison-panel">
        <ReportPanelHeader
          title="Portal totals"
          icon={BarChart3}
        ></ReportPanelHeader>
        <div
          className="analytics-comparison-scroll"
          tabIndex={0}
          role="region"
          aria-label="Portal comparison table"
        >
          <AnalyticsTable className="analytics-comparison-table">
            <caption className="sr-only">
              {monthNames} portal totals and changes
            </caption>
            <thead>
              <tr>
                <th scope="col">Metric</th>
                {months.map((m) => (
                  <th scope="col" key={m.period}>
                    {m.label}
                  </th>
                ))}
                <th scope="col">
                  Change: {latest.short} vs {previous.short}
                </th>
                <th scope="col">
                  Change %: {latest.short} vs {previous.short}
                </th>
              </tr>
            </thead>
            <tbody>
              {summaryMetrics.map(([key, label]) => {
                const baseline = previous.summary[key];
                const current = latest.summary[key];
                const delta = current - baseline;
                return (
                  <tr key={key}>
                    <th scope="row">{label}</th>
                    {months.map((m) => (
                      <td
                        key={m.period}
                        data-sort-value={m.summary[key] ?? undefined}
                        aria-describedby={
                          key === 'requests' && m.period === '2026-10'
                            ? 'october-request-coverage-note'
                            : undefined
                        }
                      >
                        {m.summary[key] === null
                          ? 'Not available'
                          : number.format(m.summary[key])}
                        {key === 'requests' && m.period === '2026-10' && (
                          <sup aria-hidden="true">*</sup>
                        )}
                      </td>
                    ))}
                    <td>
                      {delta > 0 ? '+' : ''}
                      {number.format(delta)}
                    </td>
                    <td>{comparisonChange(baseline, current)}</td>
                  </tr>
                );
              })}
            </tbody>
          </AnalyticsTable>
        </div>
        {months.some((month) => month.period === '2026-10') && (
          <p
            id="october-request-coverage-note"
            className="analytics-comparison-note"
          >
            * October API requests include Geoportal server-side requests that
            began being recorded on October 14, 2026. Earlier months omitted
            these requests. This logging change accounts for most of October’s
            increase, so the totals are not directly comparable and should not
            be interpreted as equivalent growth in usage.
          </p>
        )}
        <p className="analytics-comparison-note">
          API requests include bots and probes. Engaged visits are distinct
          visit tokens with a tracked interaction, not unique people. Download
          counts measure link clicks. A positive change indicates an increase,
          including for errors and response times.
        </p>
      </div>
      <div className="analytics-panel analytics-comparison-panel">
        <ReportPanelHeader title="Daily comparison" icon={Activity}>
          <label>
            Daily metric{' '}
            <select
              value={dailyMetric}
              onChange={(event) =>
                setDailyMetric(event.target.value as keyof typeof dailyMetrics)
              }
            >
              {Object.entries(dailyMetrics).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
        </ReportPanelHeader>
        <p className="analytics-comparison-note">
          Follow {monthNames} as separate lines to compare peaks and quieter
          days. Dates align by day of month, not weekday. Missing dates remain
          gaps.
        </p>
        <div
          className="analytics-comparison-chart"
          role="img"
          aria-label={`${dailyMetrics[dailyMetric]} for ${monthNames} as overlaid lines for each day of month. Exact values are available in the daily values table below.`}
        >
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart
              data={dailyData}
              accessibilityLayer
              margin={{ top: 12, right: 20, bottom: 8, left: 0 }}
            >
              <defs>
                {months.map((m, index) => (
                  <linearGradient
                    key={m.period}
                    id={`comparison-fill-${m.period}`}
                    x1="0"
                    y1="0"
                    x2="0"
                    y2="1"
                  >
                    <stop
                      offset="0%"
                      stopColor={
                        ['#6d28d9', '#0f766e', '#2563eb', '#b45309'][index % 4]
                      }
                      stopOpacity={0.16}
                    />
                    <stop
                      offset="100%"
                      stopColor={
                        ['#6d28d9', '#0f766e', '#2563eb', '#b45309'][index % 4]
                      }
                      stopOpacity={0}
                    />
                  </linearGradient>
                ))}
              </defs>
              <CartesianGrid {...chartTheme.grid} />
              <XAxis
                dataKey="day"
                axisLine={false}
                tickLine={false}
                tick={chartTheme.tick}
                interval={4}
                tickFormatter={(value) => `Day ${value}`}
              />
              <YAxis
                width={55}
                axisLine={false}
                tickLine={false}
                tick={chartTheme.tick}
                tickFormatter={(value) => number.format(value)}
              />
              <Tooltip
                labelFormatter={(value) => `Day ${value}`}
                formatter={(value) => number.format(Number(value))}
                cursor={chartTheme.cursor}
                contentStyle={chartTheme.tooltip}
                labelStyle={chartTheme.tooltipLabel}
              />
              <Legend wrapperStyle={{ fontSize: 12, paddingTop: 12 }} />
              {months.map((m, index) => (
                <Area
                  type="linear"
                  fill={`url(#comparison-fill-${m.period})`}
                  key={m.period}
                  dataKey={m.period}
                  name={m.label}
                  stroke={
                    ['#6d28d9', '#0f766e', '#2563eb', '#b45309'][index % 4]
                  }
                  strokeWidth={2.5}
                  strokeDasharray={['6 3', '2 3', '0'][index % 3]}
                  dot={false}
                  activeDot={{ r: 5 }}
                  connectNulls={false}
                  isAnimationActive={false}
                />
              ))}
            </AreaChart>
          </ResponsiveContainer>
        </div>
        <details>
          <summary>Daily values: {dailyMetrics[dailyMetric]}</summary>
          <div
            className="analytics-comparison-scroll"
            tabIndex={0}
            role="region"
            aria-label="Daily comparison table"
          >
            <AnalyticsTable className="analytics-comparison-table">
              <caption className="sr-only">
                Daily {dailyMetrics[dailyMetric].toLowerCase()} in {monthNames}
              </caption>
              <thead>
                <tr>
                  <th scope="col">Day of month</th>
                  {months.map((m) => (
                    <th scope="col" key={m.period}>
                      {m.label}
                    </th>
                  ))}
                  <th scope="col">
                    Change: {latest.short} vs {previous.short}
                  </th>
                  <th scope="col">
                    Change %: {latest.short} vs {previous.short}
                  </th>
                </tr>
              </thead>
              <tbody>
                {dailyData.map((row) => (
                  <tr key={row.day}>
                    <th scope="row">{row.day}</th>
                    {months.map((m) => (
                      <td key={m.period}>
                        {row[m.period] === null
                          ? '—'
                          : number.format(row[m.period]!)}
                      </td>
                    ))}
                    <td>
                      {row[latest.period] === null ||
                      row[previous.period] === null
                        ? '—'
                        : number.format(
                            row[latest.period]! - row[previous.period]!
                          )}
                    </td>
                    <td>
                      {row[latest.period] === null ||
                      row[previous.period] === null
                        ? '—'
                        : comparisonChange(
                            row[previous.period]!,
                            row[latest.period]!
                          )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </AnalyticsTable>
          </div>
        </details>
      </div>
      <p className="analytics-comparison-note">
        Monthly rankings and campus reports for every published month are
        available from the report navigation. The latest export is{' '}
        {latest.summary.exportedAt}.
      </p>
    </section>
  );
}
