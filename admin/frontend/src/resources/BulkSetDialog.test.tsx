import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { afterEach, beforeAll, expect, it, vi } from 'vitest';
import { BulkActionsMenu } from './BulkActionsMenu';

beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function () {
    this.open = false;
  };
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
const json = (value: unknown) => new Response(JSON.stringify(value));

function setup(canAssociate = true) {
  const puts: { url: string; body: unknown }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, options?: RequestInit) => {
      if (options?.method === 'PUT') {
        puts.push({ url, body: JSON.parse(String(options.body)) });
        return json({
          target_set_id: 'state',
          changed: 2,
          unchanged: 0,
          excluded: 1,
          exclusion_reasons: { 'Active jobs; finish or cancel them first': 1 },
          exclusions: [
            {
              resource_id: 'map-3',
              reason: 'Active jobs; finish or cancel them first',
            },
          ],
        });
      }
      return json({
        items: [{ set_id: 'state', title: 'State maps', status: 'active' }],
        total: 1,
        offset: 0,
        limit: 25,
      });
    })
  );
  const onPublished = vi.fn();
  const getSelection = vi.fn(async () => ({ selection_id: 'sel-1', total: 3 }));
  render(
    <RouterProvider
      router={createMemoryRouter([
        {
          path: '/',
          element: (
            <BulkActionsMenu
              allMatches={null}
              canAssociate={canAssociate}
              bulk={false}
              canSelect
              selected={['map-1', 'map-2', 'map-3']}
              exportUrl="/export"
              getSelection={getSelection}
              onPublished={onPublished}
            />
          ),
        },
      ])}
    />
  );
  return { puts, onPublished, getSelection };
}

it('moves a selection to a Set in one step and reports excluded rows', async () => {
  const { puts, onPublished, getSelection } = setup();
  fireEvent.click(screen.getByRole('button', { name: 'Bulk Actions' }));
  fireEvent.click(screen.getByRole('button', { name: 'Change Set' }));
  // The selection is saved when the dialog opens, before any destination is chosen.
  await waitFor(() => expect(getSelection).toHaveBeenCalledTimes(1));
  expect(
    screen.getByRole('heading', { name: 'Change Set for 3 Resources' })
  ).toBeInTheDocument();
  fireEvent.click(
    await screen.findByRole('button', { name: 'State maps (state)' })
  );
  await waitFor(() => expect(onPublished).toHaveBeenCalled());
  expect(getSelection).toHaveBeenCalledTimes(1);
  expect(puts).toEqual([
    {
      url: '/api/v1/admin/resources/selections/sel-1/set',
      body: { target_set_id: 'state' },
    },
  ]);
  expect(onPublished.mock.calls[0][0]).toBe(
    'Moved 2 Resources to State maps. 1 Resource excluded: map-3 (Active jobs; finish or cancel them first).'
  );
});

it('clears the Set for a selection', async () => {
  const { puts } = setup();
  fireEvent.click(screen.getByRole('button', { name: 'Bulk Actions' }));
  fireEvent.click(screen.getByRole('button', { name: 'Change Set' }));
  const remove = screen.getByRole('button', { name: 'Remove from Sets' });
  await waitFor(() => expect(remove).toBeEnabled());
  fireEvent.click(remove);
  await waitFor(() => expect(puts).toHaveLength(1));
  expect(puts[0].body).toEqual({ target_set_id: null });
});

it('requires a successful selection retry before moving or clearing', async () => {
  const { puts, getSelection } = setup();
  let finishRetry!: () => void;
  getSelection
    .mockRejectedValueOnce(new Error('Selection failed'))
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finishRetry = () => resolve({ selection_id: 'retry', total: 3 });
        })
    );
  fireEvent.click(screen.getByRole('button', { name: 'Bulk Actions' }));
  fireEvent.click(screen.getByRole('button', { name: 'Change Set' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Selection failed'
  );
  const move = await screen.findByRole('button', {
    name: 'State maps (state)',
  });
  const remove = screen.getByRole('button', { name: 'Remove from Sets' });
  expect(move).toBeDisabled();
  expect(remove).toBeDisabled();
  fireEvent.click(remove);
  expect(getSelection).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole('button', { name: 'Retry selection' }));
  expect(move).toBeDisabled();
  expect(remove).toBeDisabled();
  finishRetry();
  await waitFor(() => expect(move).toBeEnabled());
  expect(remove).toBeEnabled();
  expect(puts).toHaveLength(0);
  fireEvent.click(move);
  await waitFor(() => expect(puts).toHaveLength(1));
  expect(puts[0].url).toBe('/api/v1/admin/resources/selections/retry/set');
  expect(getSelection).toHaveBeenCalledTimes(2);
});

it('hides Change Set without association access', () => {
  setup(false);
  fireEvent.click(screen.getByRole('button', { name: 'Bulk Actions' }));
  expect(
    screen.queryByRole('button', { name: 'Change Set' })
  ).not.toBeInTheDocument();
});
