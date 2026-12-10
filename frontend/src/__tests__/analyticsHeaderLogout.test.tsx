import { render, screen } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { expect, it } from 'vitest';
import { AnalyticsHeader } from '../components/analytics/AnalyticsHeader';

it('submits sign-out to the application logout action', () => {
  const router = createMemoryRouter(
    [
      {
        path: '/analytics',
        element: <AnalyticsHeader activeReport="overview" />,
      },
    ],
    { initialEntries: ['/analytics'] }
  );
  render(<RouterProvider router={router} />);
  const form = screen
    .getByRole('button', { name: 'Sign out of analytics' })
    .closest('form');
  expect(form).toHaveAttribute('action', '/auth/logout');
  expect(form).toHaveAttribute('method', 'post');
});
