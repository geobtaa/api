import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { GroupPublication } from './GroupPublication';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
it('shows exclusions, preserves retry keys and reloads counts after a change', async () => {
  const json = (body: unknown) => new Response(JSON.stringify(body));
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(
      json({
        counts: { published: 2, draft: 1 },
        excluded: 1,
        exclusion_reasons: { 'Retired Resource': 1 },
        revision: 'one',
      })
    )
    .mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValueOnce(json({ changed: 2, target: 'draft' }))
    .mockResolvedValueOnce(
      json({ counts: { draft: 3 }, excluded: 1, revision: 'two' })
    );
  vi.stubGlobal('fetch', fetch);
  render(
    <GroupPublication
      scope="Resources in this Set"
      url="/sets/maps/publication"
    />
  );
  expect(await screen.findByText(/1 ineligible/)).toBeVisible();
  expect(screen.getByText('1 · Retired Resource')).toBeVisible();
  fireEvent.change(screen.getByRole('combobox'), {
    target: { value: 'draft' },
  });
  const action = screen.getByRole('button', { name: 'Move to draft (2)' });
  fireEvent.click(action);
  await screen.findByRole('alert');
  fireEvent.click(action);
  expect(await screen.findByText(/3 draft/)).toBeVisible();
  expect(screen.getByRole('option', { name: 'Draft' })).toBeDisabled();
  expect(fetch.mock.calls[1][1].headers).toEqual(
    fetch.mock.calls[2][1].headers
  );
  expect(screen.getByRole('status')).toHaveTextContent(
    '2 Resources moved to draft.'
  );
  fireEvent.click(screen.getByRole('button', { name: 'Refresh counts' }));
  await screen.findByRole('alert');
});

it('offers only restoration when every Resource in a Set is retired', async () => {
  const json = (body: unknown) => new Response(JSON.stringify(body));
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(
      json({ counts: {}, excluded: 2, restorable: 2, revision: 'one' })
    )
    .mockResolvedValueOnce(json({ changed: 2, target: 'draft' }))
    .mockResolvedValueOnce(
      json({
        counts: { draft: 2 },
        excluded: 0,
        restorable: 0,
        revision: 'two',
      })
    );
  vi.stubGlobal('fetch', fetch);
  render(
    <GroupPublication
      scope="Resources in this Set"
      url="/sets/maps/publication"
    />
  );
  const select = await screen.findByRole('combobox');
  for (const name of ['Draft', 'Published', 'Unpublished']) {
    expect(screen.getByRole('option', { name })).toBeDisabled();
  }
  fireEvent.change(select, { target: { value: 'restore' } });
  fireEvent.click(screen.getByRole('button', { name: 'Restore to Draft (2)' }));
  expect(fetch).toHaveBeenCalledTimes(1);
  fireEvent.click(
    screen.getByRole('button', { name: 'Restore 2 Resources to Draft' })
  );
  expect(await screen.findByText(/2 draft/)).toBeVisible();
  expect(screen.queryByRole('option', { name: 'Restore to Draft' })).toBeNull();
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({
    target: 'draft',
    restore_retired: true,
    revision: 'one',
  });
});
