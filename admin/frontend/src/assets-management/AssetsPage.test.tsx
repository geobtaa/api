import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, expect, it, vi } from 'vitest';
import { AssetsPage } from './AssetsPage';
import { resourcePath } from '../urlIds';

afterEach(() => vi.unstubAllGlobals());

it('shows adopted file details, the encoded parent link and read-only inventory', async () => {
  const item = {
    asset_id: 'key',
    revision: 1,
    filename: 'lake.zip',
    title: 'Lake survey',
    legacy_id: 'rails-id',
    resource_id: 'maps/lake',
    label: 'Survey data',
    thumbnail: false,
    position: 3,
    checksums: { md5: 'test' },
    derivatives: {
      preview: 'https://example.test/thumb.jpg',
      incomplete: 'thumb',
    },
    integrity: 'observed',
    original_url: 'https://example.test/lake.zip',
  };
  const fetch = vi.fn(
    async (url: string) =>
      new Response(
        JSON.stringify(
          url.endsWith('/options')
            ? { sets: [], types: [], manifest: false }
            : { items: [item], total: 1, limit: 25, offset: 0 }
        )
      )
  );
  vi.stubGlobal('fetch', fetch);
  render(
    <MemoryRouter>
      <AssetsPage />
    </MemoryRouter>
  );
  expect(
    await screen.findByRole('link', { name: 'maps/lake' })
  ).toHaveAttribute('href', resourcePath('maps/lake'));
  fireEvent.click(screen.getByText('Details and actions'));
  expect(screen.getByText('observed')).toBeVisible();
  expect(screen.getByRole('link', { name: 'lake.zip' })).toHaveAttribute(
    'href',
    item.original_url
  );
  expect(screen.getByRole('link', { name: 'preview' })).toHaveAttribute(
    'href',
    item.derivatives.preview
  );
  expect(screen.queryByRole('link', { name: 'incomplete' })).toBeNull();
  expect(screen.queryByText('Save asset')).toBeNull();
  fireEvent.change(screen.getByRole('textbox', { name: 'Search assets' }), {
    target: { value: 'rails-id' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Search' }));
  expect(fetch.mock.calls.some(([url]) => url.includes('q=rails-id'))).toBe(
    true
  );
});

it('shows a bridge original without offering file edits in a pilot Set', async () => {
  const asset = {
    asset_id: null,
    bridge_row_id: 21,
    legacy_id: 'rails-21',
    resource_id: 'map',
    set_id: 'pilot',
    title: 'Bridge original',
    filename: 'map.zip',
    original_url: 'https://example.test/map.zip',
    checksums: {},
    derivatives: {},
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async (url: string) =>
        new Response(
          JSON.stringify(
            url.endsWith('/options')
              ? {
                  sets: [{ set_id: 'pilot', title: 'Pilot' }],
                  types: [],
                  manifest: false,
                }
              : { items: [asset], total: 1, limit: 25, offset: 0 }
          )
        )
    )
  );
  render(
    <MemoryRouter>
      <AssetsPage />
    </MemoryRouter>
  );
  fireEvent.click(await screen.findByText('Details and actions'));
  expect(screen.getByRole('link', { name: 'map.zip' })).toHaveAttribute(
    'href',
    asset.original_url
  );
  expect(screen.queryByText('File key')).toBeNull();
  expect(screen.queryByText('Save asset')).toBeNull();
});

it('announces manifest errors and withholds confirmation until every row is valid', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async (url: string) =>
        new Response(
          JSON.stringify(
            url.endsWith('/options')
              ? {
                  sets: [],
                  types: ['download'],
                  manifest: true,
                  download_results: true,
                }
              : url.endsWith('/preview')
                ? {
                    preview_hash: 'hash',
                    valid: false,
                    rows: [
                      {
                        row: 1,
                        file_key: 'file',
                        resource_id: 'missing',
                        reference_type: 'download',
                        display_label: 'Map',
                        errors: ['Unknown Resource'],
                      },
                    ],
                  }
                : { items: [], total: 0, limit: 25, offset: 0 }
          )
        )
    )
  );
  render(
    <MemoryRouter>
      <AssetsPage />
    </MemoryRouter>
  );
  fireEvent.click(await screen.findByText('Batch upload by manifest'));
  fireEvent.change(screen.getByRole('textbox', { name: 'Manifest rows' }), {
    target: { value: 'sample' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Preview manifest' }));
  expect(await screen.findByText('Unknown Resource')).toBeVisible();
  expect(screen.getByText('1 rows. 1 with errors.')).toHaveAttribute(
    'role',
    'status'
  );
  expect(
    screen.queryByRole('button', { name: 'Confirm attachments' })
  ).toBeNull();
});
