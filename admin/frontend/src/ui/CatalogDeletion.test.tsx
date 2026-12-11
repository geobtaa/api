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
function setup(
  initial = preview,
  kind: 'sources' | 'sets' | 'resources' = 'sources',
  ids = ['source']
) {
  const fetch = vi.fn().mockResolvedValue(ok(initial));
  vi.stubGlobal('fetch', fetch);
  const done = vi.fn();
  render(
    <MemoryRouter>
      <CatalogDeletion
        kind={kind}
        ids={ids}
        title="Example record"
        done={done}
      />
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
      await screen.findByText('Also delete 2 Sets and 7 Resources')
    ).toBeVisible();
    expect(
      screen.getByRole('checkbox', { name: /Also delete/ })
    ).not.toBeChecked();
    if (cascade)
      fireEvent.click(screen.getByRole('checkbox', { name: /Also delete/ }));
    await waitFor(() =>
      expect(
        screen.getByRole('button', {
          name: cascade ? 'Delete 10 records' : 'Delete Source',
        })
      ).toBeEnabled()
    );
    fireEvent.click(
      screen.getByRole('button', {
        name: cascade ? 'Delete 10 records' : 'Delete Source',
      })
    );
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
  await screen.findByRole('checkbox', { name: /Also delete/ });
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(done).not.toHaveBeenCalled();
});
it('requires a fresh preview when the children change', async () => {
  const { fetch, done } = setup();
  await screen.findByRole('checkbox', { name: /Also delete/ });
  fetch.mockResolvedValueOnce({
    ok: false,
    status: 409,
    json: async () => ({
      detail: { code: 'stale_preview', message: 'Review the counts again.' },
    }),
  });
  fireEvent.click(screen.getByRole('button', { name: 'Delete Source' }));
  await screen.findByRole('alert');
  expect(
    screen.queryByRole('button', { name: 'Delete Source' })
  ).not.toBeInTheDocument();
  fetch.mockResolvedValueOnce(
    ok({ ...preview, counts: { sources: 1, sets: 2, resources: 8 } })
  );
  fireEvent.click(screen.getByRole('button', { name: 'Review again' }));
  expect(
    await screen.findByText('Also delete 2 Sets and 8 Resources')
  ).toBeVisible();
  expect(done).not.toHaveBeenCalled();
});

it('shows which Sets have open Tasks and disables confirmation for the affected mode', async () => {
  const { fetch } = setup();
  await screen.findByRole('checkbox', { name: /Also delete/ });
  fetch.mockResolvedValueOnce(
    ok({ ...preview, sets_with_open_tasks: ['County maps'] })
  );
  fireEvent.click(screen.getByRole('checkbox', { name: /Also delete/ }));
  expect(await screen.findByRole('alert')).toHaveTextContent('County maps');
  expect(
    screen.getByRole('button', { name: 'Delete 10 records' })
  ).toBeDisabled();
  fireEvent.click(screen.getByRole('checkbox', { name: /Also delete/ }));
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Delete Source' })).toBeEnabled()
  );
});

it('offers one decision for a named Set with no Resources and focuses Cancel', async () => {
  const { fetch, done } = setup(
    { ...preview, counts: { sources: 0, sets: 1, resources: 0 } },
    'sets',
    ['empty']
  );
  expect(
    await screen.findByText('No Resources belong to this Set.')
  ).toBeVisible();
  expect(
    screen.getByRole('dialog', { name: 'Delete this Set?' })
  ).toHaveAccessibleDescription(/Example record/);
  expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus();
  fireEvent.click(screen.getByRole('button', { name: 'Delete Set' }));
  await waitFor(() => expect(done).toHaveBeenCalledOnce());
  expect(JSON.parse(fetch.mock.calls.at(-1)![1].body)).toMatchObject({
    cascade: false,
    ids: ['empty'],
  });
});
it('explains the permitted scope when related records cannot be deleted', async () => {
  setup({ ...preview, can_cascade: false });
  expect(
    await screen.findByText(/2 Sets and 7 Resources will stay/)
  ).toBeVisible();
  expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Delete Source' })).toBeEnabled();
});
it('identifies bulk Resource deletion and explains publication impact', async () => {
  setup(
    { ...preview, counts: { sources: 0, sets: 0, resources: 2 } },
    'resources',
    ['one', 'two']
  );
  expect(
    await screen.findByRole('heading', { name: 'Delete 2 Resources?' })
  ).toBeVisible();
  expect(
    screen.getByText(/Published Resources will be unpublished/)
  ).toBeVisible();
  expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
  await waitFor(() =>
    expect(
      screen.getByRole('button', { name: 'Delete 2 Resources' })
    ).toBeEnabled()
  );
});
