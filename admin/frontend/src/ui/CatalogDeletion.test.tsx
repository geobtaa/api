import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeAll, expect, it, vi } from 'vitest';
import { CatalogDeletion } from './CatalogDeletion';

beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
});
afterEach(() => vi.unstubAllGlobals());
const preview = {
  counts: { sources: 1, sets: 2, resources: 7 },
  can_cascade: true,
  sets_with_open_tasks: [] as string[],
  preview_hash: 'version',
};
const ok = (value: unknown) => ({ ok: true, json: async () => value });
function setup(initial = preview) {
  const fetch = vi.fn().mockResolvedValue(ok(initial));
  vi.stubGlobal('fetch', fetch);
  const done = vi.fn();
  render(
    <MemoryRouter>
      <CatalogDeletion kind="sources" ids={['source']} done={done} />
    </MemoryRouter>
  );
  fireEvent.click(screen.getByRole('button', { name: 'Delete selected' }));
  return { fetch, done };
}
it.each([false, true])(
  'shows both child counts and submits the chosen cascade option %s',
  async (cascade) => {
    const { fetch, done } = setup();
    expect(
      await screen.findByText('Related records: 2 Sets, 7 Resources')
    ).toBeVisible();
    expect(
      screen.getByRole('radio', { name: 'Delete selected sources only' })
    ).toBeChecked();
    if (cascade)
      fireEvent.click(
        screen.getByRole('radio', { name: /and their related records/ })
      );
    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Confirm deletion' })
      ).toBeEnabled()
    );
    fireEvent.click(screen.getByRole('button', { name: 'Confirm deletion' }));
    await waitFor(() => expect(done).toHaveBeenCalledOnce());
    const [url, options] = fetch.mock.calls.at(-1)!;
    expect(JSON.parse(fetch.mock.calls.at(-2)![1].body).cascade).toBe(cascade);
    expect(url).toBe('/api/v1/admin/catalog-deletions');
    expect(JSON.parse(options.body)).toEqual({
      kind: 'sources',
      ids: ['source'],
      cascade,
      preview_hash: 'version',
    });
  }
);
it('cancels after preview without deleting anything', async () => {
  const { fetch, done } = setup();
  await screen.findByRole('radio', { name: /only/ });
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(done).not.toHaveBeenCalled();
});
it('requires a fresh preview when the children change', async () => {
  const { fetch, done } = setup();
  await screen.findByRole('radio', { name: /only/ });
  fetch.mockResolvedValueOnce({
    ok: false,
    status: 409,
    json: async () => ({
      detail: { code: 'stale_preview', message: 'Review the counts again.' },
    }),
  });
  fireEvent.click(screen.getByRole('button', { name: 'Confirm deletion' }));
  await screen.findByRole('alert');
  expect(
    screen.getByRole('button', { name: 'Confirm deletion' })
  ).toBeDisabled();
  fetch.mockResolvedValueOnce(
    ok({ ...preview, counts: { sources: 1, sets: 2, resources: 8 } })
  );
  fireEvent.click(screen.getByRole('button', { name: 'Review again' }));
  expect(
    await screen.findByText('Related records: 2 Sets, 8 Resources')
  ).toBeVisible();
  expect(done).not.toHaveBeenCalled();
});

it('shows which Sets have open Tasks and disables confirmation for the affected mode', async () => {
  const { fetch } = setup();
  await screen.findByRole('radio', { name: /only/ });
  fetch.mockResolvedValueOnce(
    ok({ ...preview, sets_with_open_tasks: ['County maps'] })
  );
  fireEvent.click(
    screen.getByRole('radio', { name: /and their related records/ })
  );
  expect(await screen.findByRole('alert')).toHaveTextContent('County maps');
  expect(
    screen.getByRole('button', { name: 'Confirm deletion' })
  ).toBeDisabled();
  fireEvent.click(screen.getByRole('radio', { name: /only/ }));
  await waitFor(() =>
    expect(
      screen.getByRole('button', { name: 'Confirm deletion' })
    ).toBeEnabled()
  );
});
