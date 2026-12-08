import { fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { WorkflowCatalogPage } from './WorkflowCatalogPage';
import { workflowCatalogUrl } from './catalog';

const used = {
  workflow_id: 'used',
  label: 'Seeded workflow',
  description: 'Seed',
  acquisition_mode: 'manual_curation',
  used_by_sets: true,
  used_by_lifecycles: false,
};
afterEach(() => vi.unstubAllGlobals());

it('manages entries by immutable ID and explains when a Set prevents deletion', async () => {
  const entries = [used];
  const fetch = vi.fn(async (_url: string, init?: RequestInit) => {
    let result;
    const fields = JSON.parse(String(init?.body || '{}'));
    if (init?.method === 'POST') {
      result = { ...fields, used_by_sets: false, used_by_lifecycles: false };
      entries.push(result);
    } else if (init?.method === 'PUT') {
      Object.assign(entries[1], fields);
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
      }),
    })
  );
  fireEvent.click(
    await screen.findByRole('button', { name: 'Delete Revised' })
  );
  fireEvent.click(button('Cancel'));
  fireEvent.click(button('Delete Revised'));
  fireEvent.click(button('Delete workflow'));
  await screen.findByText('Deleted Revised.');
  const table = await screen.findByRole('table');
  expect(within(table).queryByText('Revised')).toBeNull();
  expect(within(table).getByText('Seeded workflow')).toBeVisible();
});
