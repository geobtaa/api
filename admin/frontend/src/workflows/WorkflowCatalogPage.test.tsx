import { fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { WorkflowCatalogPage } from './WorkflowCatalogPage';
import { workflowCatalogUrl } from './catalog';

const admin = {
  ok: true,
  json: async () => ({
    actor: { kind: 'user', permissions: ['identity:manage'], set_ids: null },
  }),
};
const used = {
  workflow_id: 'used',
  label: 'Seeded workflow',
  description: 'Seed',
  acquisition_mode: 'manual_curation',
  edit_token: 'version-a',
  used_by_sets: true,
  used_by_lifecycles: false,
};
afterEach(() => vi.unstubAllGlobals());

it('manages entries by immutable ID and explains when a Set prevents deletion', async () => {
  const entries = [used];
  const fetch = vi.fn(async (_url: string, init?: RequestInit) => {
    if (_url.endsWith('/session')) return admin;
    let result;
    const fields = JSON.parse(String(init?.body || '{}'));
    if (init?.method === 'POST') {
      result = {
        ...fields,
        edit_token: 'version-b',
        used_by_sets: false,
        used_by_lifecycles: false,
      };
      entries.push(result);
    } else if (init?.method === 'PUT') {
      Object.assign(entries[1], fields, { edit_token: 'version-c' });
      result = entries[1];
    } else if (init?.method === 'DELETE') {
      result = entries.pop();
    } else result = entries;
    return { ok: true, json: async () => result };
  });
  vi.stubGlobal('fetch', fetch);
  render(<WorkflowCatalogPage />);
  const button = (name: string) => screen.getByRole('button', { name });
  const change = (name: string, value: string) =>
    fireEvent.change(screen.getByLabelText(name, { exact: false }), {
      target: { value },
    });
  expect(await screen.findByText('Used by Sets')).toBeVisible();
  expect(
    screen.queryByRole('button', { name: 'Delete Seeded workflow' })
  ).toBeNull();
  fireEvent.click(button('New workflow'));
  change('Workflow ID', 'staff');
  change('Label', 'Staff review');
  change('Description', 'Line one\nLine two');
  change('Acquisition mode', 'Staff referral');
  fireEvent.click(button('Save workflow'));
  await screen.findByText('Saved Staff review.');
  fireEvent.click(
    await screen.findByRole('button', { name: 'Edit Staff review' })
  );
  expect(screen.getByLabelText('Workflow ID')).toHaveAttribute('readonly');
  change('Label', 'Revised');
  fireEvent.click(button('Save workflow'));
  await screen.findByText('Saved Revised.');
  expect(fetch).toHaveBeenCalledWith(
    expect.stringContaining(workflowCatalogUrl + '/staff'),
    expect.objectContaining({
      method: 'PUT',
      body: JSON.stringify({
        label: 'Revised',
        description: 'Line one\nLine two',
        acquisition_mode: 'Staff referral',
        edit_token: 'version-b',
      }),
    })
  );
  fireEvent.click(
    await screen.findByRole('button', { name: 'Delete Revised' })
  );
  expect(screen.getByText('staff', { selector: 'code' })).toBeVisible();
  fireEvent.click(button('Cancel'));
  fireEvent.click(
    await screen.findByRole('button', { name: 'Delete Revised' })
  );
  fireEvent.click(button('Delete workflow'));
  await screen.findByText('Deleted Revised.');
  expect(fetch).toHaveBeenCalledWith(
    expect.stringContaining(workflowCatalogUrl + '/staff'),
    expect.objectContaining({
      method: 'DELETE',
      body: JSON.stringify({ edit_token: 'version-c' }),
    })
  );
  const table = await screen.findByRole('table');
  expect(within(table).queryByText('Revised')).toBeNull();
  expect(within(table).getByText('Seeded workflow')).toBeVisible();
});

it('reuses the submission key after a lost response and rotates it for a changed draft', async () => {
  const keys: string[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      if (_url.endsWith('/session')) return admin;
      if (init?.method === 'POST') {
        keys.push(new Headers(init.headers).get('Idempotency-Key')!);
        throw new Error('Lost response');
      }
      return { ok: true, json: async () => [] };
    })
  );
  render(<WorkflowCatalogPage />);
  fireEvent.click(await screen.findByRole('button', { name: 'New workflow' }));
  fireEvent.change(screen.getByLabelText(/Workflow ID/), {
    target: { value: 'maps' },
  });
  const label = screen.getByLabelText('Label');
  fireEvent.change(label, { target: { value: 'Maps' } });
  const save = screen.getByRole('button', { name: 'Save workflow' });
  fireEvent.click(save);
  await screen.findByRole('alert');
  fireEvent.click(save);
  await screen.findByRole('alert');
  fireEvent.change(label, { target: { value: 'Revised' } });
  fireEvent.click(save);
  await screen.findByRole('alert');
  expect(keys).toHaveLength(3);
  expect(keys[0]).toBeTruthy();
  expect(keys[1]).toBe(keys[0]);
  expect(keys[2]).not.toBe(keys[0]);
});

it('identifies the selected workflow when two entries share a label', async () => {
  const entries = ['maps-east', 'maps-west'].map((workflow_id) => ({
    ...used,
    workflow_id,
    label: 'Maps',
    used_by_sets: false,
  }));
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) =>
      url.endsWith('/session') ? admin : { ok: true, json: async () => entries }
    )
  );
  render(<WorkflowCatalogPage />);
  const row = await screen.findByRole('row', { name: /maps-west/ });
  fireEvent.click(within(row).getByRole('button', { name: 'Delete Maps' }));
  expect(screen.getByRole('heading', { name: 'Delete Maps?' })).toBeVisible();
  expect(screen.getByText('maps-west', { selector: 'code' })).toBeVisible();
  expect(screen.queryByText('maps-east')).toBeNull();
});

it('reads the catalog without requesting management access for catalog staff', async () => {
  const fetch = vi.fn(async (url: string) => ({
    ok: true,
    json: async () =>
      url.endsWith('/session')
        ? { actor: { kind: 'user', permissions: ['sets:read'], set_ids: null } }
        : [used],
  }));
  vi.stubGlobal('fetch', fetch);
  render(<WorkflowCatalogPage />);
  expect(await screen.findByText('Seeded workflow')).toBeVisible();
  expect(screen.queryByRole('button')).toBeNull();
  expect(fetch.mock.calls.some(([url]) => url.includes('/management'))).toBe(
    false
  );
});
