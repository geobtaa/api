import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, expect, it, vi } from 'vitest';
import { Manifest } from './Manifest';

afterEach(() => vi.unstubAllGlobals());

it('keeps a partial batch open through retry, preview and confirmation', async () => {
  const failed = {
    row: 2,
    file_key: 'readme',
    resource_id: 'test-resource',
    reference_type: 'documentation_download',
    display_label: 'Dataset guide',
  };
  const csv = [
    'file_key,resource_id,reference_type,display_label',
    '"readme","test-resource","documentation_download","Dataset guide"',
  ].join('\n');
  const fetch = vi.fn(async (url: string, options?: RequestInit) => {
    if (url.endsWith('/partial'))
      return Response.json({
        rows: [
          { ...failed, row: 1, file_key: 'points', disposition: 'applied' },
          { ...failed, disposition: 'conflicted' },
        ],
      });
    if (url.endsWith('/preview')) {
      expect(JSON.parse(String(options?.body))).toEqual({ csv });
      return Response.json({
        valid: true,
        preview_hash: 'hash',
        rows: [{ ...failed, row: 1 }],
      });
    }
    if (url.endsWith('/manifests')) {
      expect(JSON.parse(String(options?.body))).toEqual({
        csv,
        preview_hash: 'hash',
      });
      return Response.json({ batch_id: 'retry' });
    }
    if (url.endsWith('/retry'))
      return Response.json({
        rows: [{ ...failed, row: 1, disposition: 'applied' }],
      });
    throw new Error('Unexpected request: ' + url);
  });
  vi.stubGlobal('fetch', fetch);
  render(
    <MemoryRouter initialEntries={['/assets?batch=partial']}>
      <Manifest enabled canDownload={false} onComplete={() => {}} />
    </MemoryRouter>
  );
  fireEvent.click(
    await screen.findByRole('button', { name: 'Retry unsuccessful rows' })
  );
  const panel = screen.getByText('Batch upload by manifest').closest('details');
  expect(panel).toHaveAttribute('open');
  const input = screen.getByRole('textbox');
  expect(input).toHaveValue(csv);
  expect(input).toHaveFocus();
  fireEvent.click(screen.getByRole('button', { name: 'Preview manifest' }));
  const confirm = await screen.findByRole('button', {
    name: 'Confirm attachments',
  });
  expect(confirm).toBeVisible();
  fireEvent.click(confirm);
  expect(await screen.findByRole('cell', { name: 'applied' })).toBeVisible();
  expect(panel).toHaveAttribute('open');
});
