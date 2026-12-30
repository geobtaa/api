import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { resourcesFor, type OgmRecord } from 'ogm-viewer/lib';
import { ResourcePreview } from './ResourcePreview';

vi.mock('ogm-viewer', () => ({}));
const loadRecord = vi
  .fn<(record: OgmRecord) => Promise<void>>()
  .mockResolvedValue(undefined);
customElements.define(
  'ogm-viewer',
  class extends HTMLElement {
    loadRecord = loadRecord;
  }
);
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  loadRecord.mockClear();
});
const pmtiles = 'https://github.com/protomaps/PMTiles';
const link = { url: 'https://example.org/files/roads', label: 'Roads' };
const downloads = [
  link,
  { url: 'https://example.org/files/zip', label: 'ZIP' },
];
const fetchRecord = () => {
  const fetch = vi.fn(async () =>
    Response.json({
      id: 'map/a:b',
      gbl_mdVersion_s: 'Aardvark',
      dct_references_s: JSON.stringify({
        [pmtiles]: [link],
        'http://schema.org/downloadUrl': downloads,
      }),
    })
  );
  vi.stubGlobal('fetch', fetch);
  return fetch;
};
it.each(['/', '/admin/'])(
  'loads saved versions on demand under %s',
  async (base) => {
    vi.stubEnv('BASE_URL', base);
    const fetch = fetchRecord();
    const { container, rerender } = render(
      <ResourcePreview id="map/a:b" version={1} />
    );
    const trigger = screen.getByRole('button', { name: 'OGM Viewer' });
    expect(container.querySelector('ogm-viewer')).toBeNull();
    expect(fetch).not.toHaveBeenCalled();
    fireEvent.click(trigger);
    const dialog = screen.getByRole('dialog', { name: 'OGM Viewer' });
    expect(dialog).toHaveAccessibleDescription(
      'Showing the last saved version.'
    );
    const path = base + 'api/v1/admin/resources/~bWFwL2E6Yg/metadata?version=';
    await waitFor(() => expect(loadRecord).toHaveBeenCalledTimes(1));
    expect(fetch).toHaveBeenCalledWith(path + '1', expect.anything());
    const record = loadRecord.mock.calls[0][0];
    expect(resourcesFor(record)).toMatchObject([
      { kind: 'pmtiles', url: link.url },
    ]);
    expect(record.references.downloadLinks).toEqual(downloads);
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(dialog).not.toHaveAttribute('open');
    expect(container.querySelector('ogm-viewer')).toBeNull();
    rerender(<ResourcePreview id="map/a:b" version={2} />);
    fireEvent.click(trigger);
    await waitFor(() => expect(loadRecord).toHaveBeenCalledTimes(2));
    expect(fetch).toHaveBeenCalledWith(path + '2', expect.anything());
  }
);
it('switches between two files of the same type without another request', async () => {
  const fetch = fetchRecord();
  fetch.mockResolvedValueOnce(
    Response.json({
      id: 'map',
      gbl_mdVersion_s: 'Aardvark',
      dct_references_s: JSON.stringify({
        [pmtiles]: [link, { url: 'https://example.org/other', label: 'Lakes' }],
      }),
    })
  );
  render(<ResourcePreview id="map" version={1} />);
  fireEvent.click(screen.getByRole('button', { name: 'OGM Viewer' }));
  const picker = await screen.findByRole('combobox', { name: 'PMTiles' });
  expect(picker).toHaveValue(link.url);
  expect(screen.getByRole('option', { name: /Lakes/ })).toBeVisible();
  fireEvent.change(picker, { target: { value: 'https://example.org/other' } });
  await waitFor(() => expect(loadRecord).toHaveBeenCalledTimes(2));
  expect(loadRecord.mock.calls[1][0].references.pmtilesUrl).toBe(
    'https://example.org/other'
  );
  expect(fetch).toHaveBeenCalledTimes(1);
});
it('reports metadata failures and lets staff retry', async () => {
  const fetch = fetchRecord();
  fetch.mockResolvedValueOnce(new Response(null, { status: 404 }));
  render(<ResourcePreview id="map" version={1} />);
  const trigger = screen.getByRole('button', { name: 'OGM Viewer' });
  fireEvent.click(trigger);
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Preview could not load'
  );
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  fireEvent.click(trigger);
  await waitFor(() => expect(loadRecord).toHaveBeenCalledTimes(1));
});
