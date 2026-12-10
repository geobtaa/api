import { render, screen } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { expect, it } from 'vitest';
import AnalyticsLogin from '../../app/routes/analytics.login';

it('offers institutional sign-in and explains invitation access', () => {
  const router = createMemoryRouter(
    [{ path: '/analytics/login', Component: AnalyticsLogin }],
    { initialEntries: ['/analytics/login'] }
  );
  render(<RouterProvider router={router} />);
  expect(
    screen.getByRole('button', { name: 'Sign in with your institution' })
  ).toBeInTheDocument();
  expect(screen.queryByLabelText('Password')).toBeNull();
  expect(
    screen.getByText(/Your access lasts for 24 hours/)
  ).toBeInTheDocument();
});
