import { afterEach, expect, it, vi } from 'vitest';
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { ConversationProvider } from '../../context/ConversationContext';
import { GeoportalChat } from '../../components/search/GeoportalChat';
import { routeQuestion } from '../../utils/conversation';
import type { GeoDocument } from '../../types/api';
vi.mock('../../services/api', () => ({ getVisitToken: () => 'test-visit' }));
afterEach(() => {
  vi.unstubAllGlobals();
  sessionStorage.removeItem('btaa.research.v2');
});

it('routes questions without affecting advanced, quoted or identifier searches', () => {
  const empty = new URLSearchParams();
  expect(routeQuestion('Show me maps', 'auto', empty)).toBe(true);
  expect(routeQuestion('Where are maps?', 'keyword', empty)).toBe(false);
  expect(
    routeQuestion('Show me maps', 'auto', new URLSearchParams('adv_q=[]'))
  ).toBe(false);
  for (const q of [
    '"show me maps"',
    'msn-id-1896',
    '10.1/23',
    'title:maps',
    'maps AND books',
  ]) {
    expect(routeQuestion(q, 'ask', empty)).toBe(false);
  }
});

it('limits selection to five and retries a failed turn with the same constraints', async () => {
  const api = vi
    .fn()
    .mockResolvedValueOnce(new Response('{}', { status: 503 }))
    .mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          answer: 'Cited match [1]',
          steps: [
            {
              topic: 'roads',
              indispensable: ['Roadway counts'],
              accepted_alternatives: ['Volume estimates'],
              tried: ['roads'],
              count: 1,
              fit: 'supported',
              sources: ['route'],
              time_role: 'observation',
              assessments: [
                {
                  id: 'local',
                  title: 'Local counts',
                  evidence: [
                    {
                      kind: 'variable',
                      value: 'daily traffic',
                      field: 'dct_description_sm',
                      excerpt: 'Measured daily traffic.',
                    },
                  ],
                  fit: 'partial',
                  origin: 'reviewer',
                  reason: 'vintage',
                  detail: 'Only one year.',
                  requirement: 'traffic',
                  use: 'Compare traffic by route.',
                  rechecked_from: 'invalid_passage',
                  repair: 'component',
                },
                {
                  id: 'news',
                  title: 'A history of highways',
                  fit: 'rejected',
                  origin: 'reviewer',
                  reason: 'background',
                  detail: 'Only historical context.',
                },
                {
                  id: 'early/roads',
                  title: 'Early roads',
                  fact: 'date_conflict',
                  fit: 'rejected',
                  origin: 'reviewer',
                  reason: 'vintage',
                  detail: 'Dates fall outside the study period.',
                  excerpt: 'Surveyed in 1935.',
                },
                {
                  id: 'late',
                  title: 'Route changes',
                  fit: 'unchecked',
                  origin: 'system',
                  reason: 'timeout',
                  detail: 'The record check timed out.',
                },
              ],
              probes: [
                {
                  operation: 'initial',
                  term: 'highways',
                  hits: 100,
                  candidates: 7,
                  area: 'Delaware',
                  years: ['1990', '2000'],
                  filters: ['Maps'],
                },
                {
                  operation: 'coverage',
                  term: 'transport',
                  hits: 290,
                  candidates: 10,
                  area: 'Delaware',
                  years: ['', ''],
                  filters: [],
                },
              ],
            },
            { topic: 'paths', tried: ['paths'], count: 0, fit: 'partial' },
            { topic: 'parks', tried: ['parks'], count: 0, fit: 'missing' },
            { topic: 'bikeways', tried: ['bikeways', 'bike paths'], count: 0 },
          ],
          compatibility: [
            'Check that the polygons use the same boundary definition.',
          ],
          method: 'Align both layers first.',
          status: 'answered',
          citations: [],
          suggestions: [],
          dictionary_matches: [],
          search_url: '/search?q=roads',
        })
      )
    );
  vi.stubGlobal('fetch', api);
  const results = Array.from({ length: 6 }, (_, i) => ({
    id: String(i),
    attributes: { ogm: { dct_title_s: 'Record ' + i } },
  })) as GeoDocument[];
  render(
    <MemoryRouter initialEntries={['/search?q=roads']}>
      <ConversationProvider enabled>
        <GeoportalChat results={results} />
      </ConversationProvider>
    </MemoryRouter>
  );
  fireEvent.click(screen.getByRole('button', { name: /Ask about specific/ }));
  for (const box of screen.getAllByRole('checkbox').slice(0, 5))
    fireEvent.click(box);
  expect(screen.getAllByRole('checkbox')[5]).toBeDisabled();
  fireEvent.click(screen.getByText('Compare selected'));
  await waitFor(() => expect(screen.getByRole('alert')).toBeInTheDocument());
  fireEvent.click(screen.getByText('Retry'));
  expect(
    await screen.findByText('Cited match [1]', { selector: 'article p' })
  ).toBeInTheDocument();
  expect(screen.getByText('roads')).toBeInTheDocument();
  expect(screen.getByText(/Supported by catalog evidence/)).toBeInTheDocument();
  expect(screen.getByText(/Partial lead/)).toBeInTheDocument();
  expect(screen.getByText(/No verified source/)).toBeInTheDocument();
  fireEvent.click(screen.getByText('How I searched'));
  const checks = screen.getByRole('region', { name: 'Record checks' });
  expect(checks).toHaveTextContent('Rejected · Early roads');
  expect(checks).toHaveTextContent('Dates fall outside the study period.');
  expect(checks).toHaveTextContent('Surveyed in 1935.');
  expect(checks).toHaveTextContent('Unchecked · Route changes');
  expect(checks).toHaveTextContent('Useful for · traffic');
  expect(checks).toHaveTextContent('Compare traffic by route.');
  expect(checks).toHaveTextContent('Rechecked');
  expect(screen.getByText(/Roadway counts/)).toBeInTheDocument();
  expect(screen.getByText(/Volume estimates/)).toBeInTheDocument();
  fireEvent.click(screen.getByText('Catalog evidence (1)'));
  expect(checks).toHaveTextContent('Measured daily traffic.');
  expect(checks).toHaveTextContent('dct_description_sm');
  expect(checks).toHaveTextContent('Date checked against catalog');
  expect(checks).toHaveTextContent('Input verified in excerpt');
  expect(screen.getByText('A history of highways')).not.toBeVisible();
  fireEvent.click(screen.getByText('Background only (1)'));
  expect(screen.getByText('A history of highways')).toBeVisible();
  expect(screen.getByRole('link', { name: 'Early roads' })).toHaveAttribute(
    'href',
    '/resources/early%2Froads'
  );
  expect(screen.getByText(/Dates refer to observation/)).toBeInTheDocument();
  expect(
    screen.getByText(
      /highways · Delaware · Maps · 1990–2000 — 100 catalog hits, 7 shortlisted/
    )
  ).toBeInTheDocument();
  expect(
    screen.getByText(/transport · Delaware — 290 catalog hits, 10 shortlisted/)
  ).toBeInTheDocument();
  expect(screen.getByText(/Also tried bike paths/)).toBeInTheDocument();
  expect(
    screen.getByRole('region', { name: 'Using these sources together' })
  ).toHaveTextContent(
    'Check that the polygons use the same boundary definition.'
  );
  expect(screen.getByText(/Align both layers first/)).toBeInTheDocument();
  expect(api.mock.calls[0][1].body).toBe(api.mock.calls[1][1].body);
  expect(JSON.parse(api.mock.calls[0][1].body)).toMatchObject({
    selected_ids: ['0', '1', '2', '3', '4'],
    search_params: 'q=roads',
  });
});

it.each([true, false])(
  'keeps leads separate in the answer and follow-up with recommendations %s',
  async (hasMatch) => {
    const source = (id: string, title: string) => ({
      id,
      title,
      url: '/resources/' + id,
      field: 'dct_title_s',
      excerpt: title,
      preview: '/preview/' + id,
    });
    const recommendations = hasMatch ? [source('a', 'Pier locations')] : [];
    const leads = [
      source('b', 'Shoreline observations'),
      source('c', 'Port records'),
    ];
    const turn = {
      question: 'Which records?',
      answer: hasMatch ? 'Use the pier survey. [1]' : 'I found possible leads.',
      status: hasMatch ? 'answered' : 'results',
      citations: recommendations,
      dictionary_matches: [],
      suggestions: [],
      evidence_groups: { recommendations, leads },
      search_url: '/search?q=pier',
      steps: [
        {
          topic: 'Water depth',
          tried: ['depth'],
          fit: 'partial',
          count: 0,
          assessments: [
            {
              id: 'b',
              title: leads[0].title,
              fit: 'partial',
              detail: 'The measurement units are missing.',
              use: 'Compare observation locations.',
            },
            ...(hasMatch
              ? [
                  {
                    id: 'a',
                    title: recommendations[0].title,
                    fit: 'partial',
                    detail: 'Vertical accuracy is unknown.',
                  },
                ]
              : []),
          ],
        },
      ],
    };
    sessionStorage.setItem(
      'btaa.research.v2',
      JSON.stringify({ turns: [turn] })
    );
    const api = vi.fn().mockResolvedValue(new Response('{}', { status: 503 }));
    vi.stubGlobal('fetch', api);
    render(
      <MemoryRouter initialEntries={['/ask']}>
        <ConversationProvider enabled>
          <GeoportalChat results={[]} />
        </ConversationProvider>
      </MemoryRouter>
    );
    const region = await screen.findByRole('region', {
      name: 'Research leads',
    });
    expect(
      within(region).getByRole('link', { name: leads[0].title })
    ).toHaveAttribute('href', leads[0].url);
    expect(region).toHaveTextContent('The measurement units are missing.');
    expect(region).toHaveTextContent('Compare observation locations.');
    expect(
      within(region).getByText('Port records', { selector: 'a' })
    ).not.toBeVisible();
    fireEvent.click(within(region).getByText('More leads (1)'));
    expect(
      within(region).getByRole('link', { name: 'Port records' })
    ).toBeVisible();
    if (hasMatch) {
      expect(
        screen.getByRole('heading', { name: 'Recommendations (1)' })
      ).toBeInTheDocument();
      expect(
        screen.getByRole('link', { name: 'Source 1, Pier locations' })
      ).toBeVisible();
      expect(
        screen.getByText(/Vertical accuracy is unknown/, {
          selector: 'p.text-gray-700',
        })
      ).toBeVisible();
      expect(region).not.toHaveTextContent('Pier locations');
    } else {
      expect(
        screen.queryByRole('heading', { name: /Recommendations/ })
      ).toBeNull();
      expect(
        screen.getByText('I found possible leads.', { selector: 'article p' })
      ).toBeVisible();
    }
    const input = screen.getByRole('textbox', { name: 'Message Geoportal' });
    fireEvent.change(input, { target: { value: 'Check the second lead' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(api).toHaveBeenCalled());
    expect(JSON.parse(api.mock.calls[0][1].body).history[0]).toMatchObject({
      citation_ids: hasMatch ? ['a'] : [],
      recommendation_ids: hasMatch ? ['a'] : [],
      lead_ids: ['b', 'c'],
    });
  }
);
