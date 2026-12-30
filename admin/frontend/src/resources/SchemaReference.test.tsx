import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, expect, it, vi } from 'vitest';
import App from '../App';

const base = {
  data_type: 'String',
  multiple: false,
  choices: [],
  control: 'Text input',
  population: 'Manual',
  required_to_publish: false,
  ogm_warning: true,
};
const data = {
  attributes: [
    {
      ...base,
      section: 'Credits',
      name: 'schema_provider_s',
      label: 'Institutional Holdings',
      description: 'Hosting institution',
      csv_heading: 'Institutional Holdings',
      legacy_csv_heading: 'Provider',
      example: 'University of Minnesota',
    },
    {
      ...base,
      section: 'Categories',
      name: 'gbl_resourceClass_sm',
      label: 'Resource Class',
      description: 'Top-level category',
      required_to_publish: true,
      choices: ['Datasets', 'Maps'],
      example: 'Maps',
      csv_example: 'Maps',
      csv_heading: 'Resource Class',
      multiple: true,
    },
    {
      ...base,
      section: 'Distributions',
      name: 'dct_references_s',
      label: 'Distributions',
      description: 'Access URLs',
      control: 'Nested table',
      csv_heading: null,
      example: 'https://example.org/maps',
    },
  ],
  distribution_types: [
    { distribution_type: 'Download', uri: 'http://schema.org/downloadUrl' },
  ],
};
const ok = { ok: true, json: async () => data };
function open(path = '/schema') {
  render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>
  );
}
afterEach(() => vi.unstubAllGlobals());

it('searches CSV headings and technical names and combines filters without reloading', async () => {
  const fetch = vi.fn().mockResolvedValue(ok);
  vi.stubGlobal('fetch', fetch);
  open('/schema?section=Credits');
  const search = await screen.findByRole('searchbox', {
    name: 'Search attributes',
  });
  expect(screen.getByRole('status')).toHaveTextContent('1 of 3');
  fireEvent.change(search, { target: { value: 'PROVIDER' } });
  fireEvent.click(
    screen.getByText('Institutional Holdings', { selector: 'summary *' })
  );
  expect(screen.getByText(/Standard heading/)).toHaveTextContent(
    'Institutional Holdings'
  );
  expect(screen.getByText(/Also accepts/)).toHaveTextContent('Provider');
  expect(screen.getByText('University of Minnesota')).toBeVisible();
  fireEvent.change(screen.getByRole('combobox', { name: 'Show' }), {
    target: { value: 'Required to publish' },
  });
  expect(screen.getByText(/No matching attributes/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Reset filters' }));
  expect(screen.getByRole('status')).toHaveTextContent('3 of 3');
  fireEvent.change(search, { target: { value: 'gbl_resourceClass_sm' } });
  fireEvent.click(
    screen.getByText('gbl_resourceClass_sm', { selector: 'summary code' })
  );
  expect(screen.getByText('Datasets · Maps')).toBeVisible();
  expect(screen.getByText(/Example cell/)).toHaveTextContent(
    'Example cell Maps'
  );
  fireEvent.change(search, { target: { value: 'downloadUrl' } });
  fireEvent.click(screen.getByText('dct_references_s'));
  expect(screen.getByText('http://schema.org/downloadUrl')).toBeVisible();
  expect(screen.getByText(/Excluded from the standard/)).toBeVisible();
  expect(fetch).toHaveBeenCalledTimes(1);
});

it('offers retry if the schema cannot be read', async () => {
  vi.stubGlobal(
    'fetch',
    vi
      .fn()
      .mockResolvedValueOnce({ ok: false, status: 403 })
      .mockResolvedValueOnce(ok)
  );
  open();
  expect(await screen.findByRole('alert')).toHaveTextContent('permission');
  expect(screen.queryByText('Institutional Holdings')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByRole('searchbox')).toBeVisible();
});
