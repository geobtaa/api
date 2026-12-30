import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { ResourcePreview } from './ResourcePreview';

vi.mock('ogm-viewer', () => ({}));
afterEach(() => vi.unstubAllEnvs());

it.each(['/', '/admin/'])(
  'loads saved versions on demand under %s',
  async (base) => {
    vi.stubEnv('BASE_URL', base);
    const { container, rerender } = render(
      <ResourcePreview id="map/a:b" version={1} />
    );
    const trigger = screen.getByRole('button', { name: 'OGM Viewer' });
    expect(container.querySelector('ogm-viewer')).toBeNull();
    fireEvent.click(trigger);
    const dialog = screen.getByRole('dialog', { name: 'OGM Viewer' });
    expect(dialog).toHaveAccessibleDescription(
      'Showing the last saved version.'
    );
    const path = base + 'api/v1/admin/resources/~bWFwL2E6Yg/metadata?version=';
    await waitFor(() =>
      expect(dialog.querySelector('ogm-viewer')).toHaveAttribute(
        'record-url',
        path + '1'
      )
    );
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(dialog).not.toHaveAttribute('open');
    expect(container.querySelector('ogm-viewer')).toBeNull();
    rerender(<ResourcePreview id="map/a:b" version={2} />);
    fireEvent.click(trigger);
    await waitFor(() =>
      expect(dialog.querySelector('ogm-viewer')).toHaveAttribute(
        'record-url',
        path + '2'
      )
    );
  }
);
