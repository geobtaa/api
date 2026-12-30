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
  const dialog = screen.getByRole('dialog');
  expect(dialog).toHaveTextContent('Resources in this Set');
  expect(dialog).toHaveTextContent('1 · Retired Resource');
  expect(dialog).toHaveTextContent('direct link');
  expect(fetch).toHaveBeenCalledTimes(1);
  const confirm = () =>
    fireEvent.click(
      screen.getByRole('button', { name: 'Move 2 Resources to draft' })
    );
  confirm();
  await screen.findByRole('alert');
  fireEvent.click(action);
  confirm();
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

it('requires fresh counts and another confirmation after a Source change', async () => {
  const summary = (published: number, revision: string) =>
    new Response(
      JSON.stringify({ counts: { published }, excluded: 0, revision })
    );
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(summary(3, 'old'))
    .mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          detail: { code: 'stale_preview', message: 'Resources changed' },
        }),
        { status: 409 }
      )
    )
    .mockResolvedValueOnce(summary(4, 'new'))
    .mockResolvedValueOnce(
      new Response(JSON.stringify({ changed: 4, target: 'unpublished' }))
    )
    .mockResolvedValueOnce(summary(0, 'saved'));
  vi.stubGlobal('fetch', fetch);
  render(
    <GroupPublication
      scope="Resources in Source “Atlas”"
      url="/sources/atlas/publication"
    />
  );
  async function review(count: number) {
    fireEvent.change(await screen.findByRole('combobox'), {
      target: { value: 'unpublished' },
    });
    fireEvent.click(
      screen.getByRole('button', { name: `Unpublish (${count})` })
    );
    expect(screen.getByRole('dialog')).toHaveTextContent('Source “Atlas”');
    return screen.getByRole('button', { name: `Unpublish ${count} Resources` });
  }
  fireEvent.click(await review(3));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Resources changed'
  );
  expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Refresh counts' }));
  const confirm = await review(4);
  expect(fetch).toHaveBeenCalledTimes(3);
  fireEvent.click(confirm);
  expect(await screen.findByText(/4 Resources unpublished/)).toBeVisible();
  expect(JSON.parse(fetch.mock.calls[3][1].body)).toEqual({
    target: 'unpublished',
    revision: 'new',
  });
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

it('publishes complete Resources and lists what the others are missing', async () => {
  const json = (body: unknown) => new Response(JSON.stringify(body));
  const summary = (counts: object, revision: string) =>
    json({
      counts,
      excluded: 0,
      restorable: 0,
      exclusion_reasons: {},
      revision,
    });
  vi.stubGlobal(
    'fetch',
    vi
      .fn()
      .mockResolvedValueOnce(summary({ draft: 5 }, 'one'))
      .mockResolvedValueOnce(
        json({
          changed: 2,
          target: 'published',
          incomplete: 3,
          report_url: '/api/v1/admin/resources/exclusions/id?operation=sets',
          incomplete_resources: [
            { resource_id: 'map-1', missing: ['Resource Class'] },
            { resource_id: 'map-2', missing: ['Title', 'Resource Class'] },
          ],
        })
      )
      .mockResolvedValueOnce(summary({ draft: 3, published: 2 }, 'two'))
  );
  render(<GroupPublication scope="Resources" url="/sets/maps/publication" />);
  fireEvent.change(await screen.findByRole('combobox'), {
    target: { value: 'published' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Publish (5)' }));
  expect(screen.getByRole('dialog')).toHaveTextContent('listed afterward');
  fireEvent.click(screen.getByRole('button', { name: 'Publish 5 Resources' }));
  expect(await screen.findByText(/2 Resources published/)).toHaveTextContent(
    '3 Resources not published. Add the missing metadata, then publish again: map-1 (Resource Class); map-2 (Title, Resource Class); and 1 more.'
  );
  expect(await screen.findByText(/3 draft/)).toBeVisible();
  expect(
    screen.getByRole('link', { name: /Download all excluded/ })
  ).toHaveAttribute('href', expect.stringContaining('/exclusions/id'));
});
