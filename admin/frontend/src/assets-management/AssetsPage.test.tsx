import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeAll, expect, it, vi } from 'vitest';
import { AssetsPage } from './AssetsPage';
import { resourcePath } from '../urlIds';

beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.setAttribute('open', '');
  };
});
afterEach(() => vi.unstubAllGlobals());

it('shows adopted file details, the encoded parent link and read-only inventory', async () => {
  const item = {
    asset_id: 'key',
    revision: 1,
    filename: 'lake.zip',
    title: 'Lake survey',
    legacy_id: 'rails-id',
    resource_id: 'maps/lake',
    resource_title: 'Lake maps',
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
            ? { writes_enabled: true, sets: [], types: [], manifest: false }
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
    await screen.findByRole('link', { name: 'Lake maps' })
  ).toHaveAttribute('href', resourcePath('maps/lake'));
  expect(
    screen.getByRole('link', { name: 'Open original lake.zip' })
  ).toHaveAttribute('href', item.original_url);
  expect(
    screen.getByRole('img', { name: 'Preview of lake.zip' })
  ).toHaveAttribute('src', item.derivatives.preview);
  expect(screen.getByRole('link', { name: 'preview' })).toHaveAttribute(
    'href',
    item.derivatives.preview
  );
  expect(screen.queryByRole('link', { name: 'incomplete' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Details for lake.zip' }));
  expect(screen.getByRole('dialog')).toBeVisible();
  expect(screen.getByText('observed')).toBeVisible();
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
    resource_thumbnail_url: 'https://example.test/resource.jpg',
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
                  writes_enabled: true,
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
  expect(await screen.findByText('Resource preview')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'List' }));
  expect(
    screen.getByRole('link', { name: 'Open original map.zip' })
  ).toHaveAttribute('href', asset.original_url);
  fireEvent.click(screen.getByRole('button', { name: 'Details for map.zip' }));
  expect(screen.queryByText('File key')).toBeNull();
  expect(screen.queryByText('Save asset')).toBeNull();
});

it('previews small originals and recovers from unavailable images', async () => {
  const item = {
    asset_id: null,
    bridge_row_id: 4,
    resource_id: 'map',
    title: 'Map',
    filename: 'map.png',
    media_type: 'image/png',
    byte_count: 300,
    original_url: 'https://example.test/original',
    resource_thumbnail_url: 'https://example.test/context',
    checksums: {},
    derivatives: { thumb: 'https://example.test/small' },
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async (url: string) =>
        new Response(
          JSON.stringify(
            url.endsWith('/options')
              ? { writes_enabled: true, sets: [], types: [], manifest: false }
              : { items: [item], total: 1, limit: 25, offset: 0 }
          )
        )
    )
  );
  render(
    <MemoryRouter>
      <AssetsPage />
    </MemoryRouter>
  );
  const preview = await screen.findByRole('img', {
    name: 'Preview of map.png',
  });
  expect(preview).toHaveAttribute('src', item.derivatives.thumb);
  fireEvent.error(preview);
  expect(preview).toHaveAttribute('src', item.original_url);
  fireEvent.error(preview);
  expect(screen.getByText('Resource preview')).toBeVisible();
  expect(preview).toHaveAttribute('src', item.resource_thumbnail_url);
  fireEvent.error(preview);
  expect(screen.queryByRole('img')).toBeNull();
  expect(
    screen.getByRole('link', { name: 'Open original map.png' })
  ).toBeVisible();
});

it('announces manifest errors and withholds confirmation when no rows are ready', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async (url: string) =>
        new Response(
          JSON.stringify(
            url.endsWith('/options')
              ? {
                  writes_enabled: true,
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
  expect(screen.getByText('1 row. 0 ready, 1 excluded.')).toHaveAttribute(
    'role',
    'status'
  );
  expect(
    screen.queryByRole('button', { name: 'Confirm attachments' })
  ).toBeNull();
});

it('offers upload from a Resource link using only its ID', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async (url: string) =>
        new Response(
          JSON.stringify(
            url.includes('/options?resource_id=maps%2Flake')
              ? {
                  can_attach: true,
                  writes_enabled: true,
                  sets: [],
                  deleted_inbox_set_ids: ['old-set'],
                  types: ['download'],
                }
              : { items: [], total: 0, offset: 0, limit: 25 }
          )
        )
    )
  );
  render(
    <MemoryRouter initialEntries={['/assets?resource_id=maps%2Flake']}>
      <AssetsPage />
    </MemoryRouter>
  );
  fireEvent.click(await screen.findByText('Upload to this Resource'));
  expect(screen.getByRole('button', { name: 'Choose files' })).toBeVisible();
  expect(screen.queryByRole('combobox', { name: 'Private inbox' })).toBeNull();
});

it.each([false, true])(
  'offers attach and confirmed deletion for a managed inbox file (Set deleted: %s)',
  async (deleted) => {
    const asset = {
      asset_id: 'key',
      resource_id: null,
      set_id: 'pilot',
      filename: 'lake.zip',
      title: 'Lake',
      revision: 1,
      derivatives: {},
      checksums: {},
    };
    const fetch = vi.fn(
      async (url: string) =>
        new Response(
          JSON.stringify(
            url.endsWith('/options')
              ? {
                  writes_enabled: true,
                  sets: [
                    { set_id: deleted ? 'other' : 'pilot', title: 'Pilot' },
                  ],
                  deleted_inbox_set_ids: deleted ? ['pilot'] : [],
                  types: ['download'],
                }
              : { items: [asset], total: 1, offset: 0, limit: 25 }
          )
        )
    );
    vi.stubGlobal('fetch', fetch);
    render(
      <MemoryRouter>
        <AssetsPage />
      </MemoryRouter>
    );
    fireEvent.click(await screen.findByText('Add asset'));
    expect(screen.getByRole('button', { name: 'Choose files' })).toBeVisible();
    expect(screen.queryByText('Private inbox')).toBeNull();
    fireEvent.click(
      await screen.findByRole('button', { name: 'Manage lake.zip' })
    );
    expect(screen.getByLabelText(/Attach to Resource ID/)).toBeVisible();
    if (deleted)
      expect(screen.getByLabelText(/Attach to Resource ID/)).toBeRequired();
    expect(
      screen.queryByRole('button', { name: 'Confirm deletion' })
    ).toBeNull();
    fireEvent.click(screen.getByLabelText('Delete asset'));
    expect(
      screen.getByRole('button', { name: 'Confirm deletion' })
    ).toBeVisible();
  }
);

it('collects chosen and dropped files for review before upload', async () => {
  const fetch = vi.fn(
    async (url: string) =>
      new Response(
        JSON.stringify(
          url.endsWith('/options')
            ? {
                writes_enabled: true,
                sets: [{ set_id: 'pilot', title: 'Pilot' }],
                types: ['download'],
                max_upload_bytes: 8,
              }
            : { items: [], total: 0, limit: 25, offset: 0 }
        )
      )
  );
  vi.stubGlobal('fetch', fetch);
  render(
    <MemoryRouter>
      <AssetsPage />
    </MemoryRouter>
  );
  fireEvent.click(await screen.findByText('Add asset'));
  const picker = screen.getByLabelText('Files');
  const open = vi.spyOn(picker, 'click');
  fireEvent.click(screen.getByRole('button', { name: 'Choose files' }));
  expect(open).toHaveBeenCalledOnce();
  expect(
    screen.getByRole('button', { name: 'Choose files' })
  ).toHaveAccessibleDescription('8 bytes per file');
  fireEvent.change(picker, {
    target: { files: [new File(['oversized'], 'large.zip')] },
  });
  expect(
    screen.getByText('Skipped large.zip. Maximum size is 8 bytes per file.')
  ).toBeVisible();
  expect(screen.queryByRole('list', { name: 'Selected files' })).toBeNull();
  const file = new File(['metadata'], 'survey.xml');
  fireEvent.change(picker, { target: { files: [file] } });
  const zone = screen.getByRole('group', { name: 'File drop area' });
  const dataTransfer = {
    types: ['Files'],
    files: [new File(['second'], 'survey.xml')],
  };
  fireEvent.dragEnter(zone, { dataTransfer });
  expect(screen.getByText('Release to add files')).toBeVisible();
  fireEvent.drop(zone, { dataTransfer });
  expect(screen.getByText('Drag and drop files here')).toBeVisible();
  expect(screen.getByText('2 files selected')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Upload 2 files' })).toBeEnabled();
  fireEvent.click(
    screen.getAllByRole('button', { name: 'Remove survey.xml' })[0]
  );
  expect(screen.getByRole('button', { name: 'Upload 1 file' })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'Remove survey.xml' }));
  expect(screen.queryByRole('list', { name: 'Selected files' })).toBeNull();
  expect(fetch.mock.calls.some(([url]) => url.endsWith('/uploads'))).toBe(
    false
  );
});

it('allows uploads to My inbox even when there are no Set inboxes', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async (url: string) =>
        new Response(
          JSON.stringify(
            url.endsWith('/options')
              ? {
                  personal_inbox: true,
                  writes_enabled: true,
                  sets: [],
                  types: ['download'],
                  max_upload_bytes: 1024,
                }
              : { items: [], total: 0, offset: 0, limit: 25 }
          )
        )
    )
  );
  render(
    <MemoryRouter>
      <AssetsPage />
    </MemoryRouter>
  );
  fireEvent.click(await screen.findByText('Add asset'));
  fireEvent.change(screen.getByLabelText('Files'), {
    target: { files: [new File(['test'], 'map.txt')] },
  });
  expect(screen.getByRole('button', { name: 'Upload 1 file' })).toBeEnabled();
});

it('continues a selection after one failed upload and retries only the failed file', async () => {
  const uploads: string[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith('/options'))
        return Response.json({
          writes_enabled: true,
          personal_inbox: true,
          sets: [],
          types: ['download'],
          max_upload_bytes: 1024,
        });
      if (url.endsWith('/uploads')) {
        uploads.push(JSON.parse(String(init?.body)).filename);
        if (uploads.length === 1)
          return Response.json(
            {
              detail: {
                code: 'scan_unavailable',
                message: 'Retry verification.',
              },
            },
            { status: 503 }
          );
        return Response.json({ form: null });
      }
      if (url.endsWith('/verify')) return Response.json({ revision: 1 });
      return Response.json({ items: [], total: 0, limit: 25, offset: 0 });
    })
  );
  render(
    <MemoryRouter>
      <AssetsPage />
    </MemoryRouter>
  );
  fireEvent.click(await screen.findByText('Add asset'));
  const files = ['first.gpkg', 'second.pmtiles'].map(
    (name) => new File(['asset'], name)
  );
  fireEvent.change(screen.getByLabelText('Files'), { target: { files } });
  fireEvent.click(screen.getByRole('button', { name: 'Upload 2 files' }));
  expect(await screen.findByText(/1 of 2 uploaded/)).toBeVisible();
  expect(screen.getByRole('alert')).toHaveTextContent('Retry verification.');
  fireEvent.click(screen.getByRole('button', { name: 'Upload 1 file' }));
  expect(await screen.findByText('Files added to the inbox.')).toBeVisible();
  expect(uploads).toEqual(['first.gpkg', 'second.pmtiles', 'first.gpkg']);
});
