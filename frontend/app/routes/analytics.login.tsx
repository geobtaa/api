/* eslint-disable react-refresh/only-export-components */
import {
  ArrowRight,
  LockKeyhole,
  AlertCircle,
  ExternalLink,
} from 'lucide-react';
import { AnalyticsHeader } from '../../src/components/analytics/AnalyticsHeader';
import { primaryCtaClass } from '../../src/styles/cta';
import '../../src/styles/analytics.css';
import '../../src/styles/analytics-login.css';
import { Form, data, useSearchParams } from 'react-router';
import { analyticsHeaders } from '../lib/analytics-auth.server';
import { safeNext } from '../../src/utils/authReturnPath';

export const headers = () => analyticsHeaders;
export const meta = () => [
  { title: 'Sign in — BTAA Analytics' },
  { name: 'robots', content: 'noindex, nofollow' },
];
export function loader() {
  return data(null, { headers: analyticsHeaders });
}

export default function AnalyticsLogin() {
  const [params] = useSearchParams();
  const errors: Record<string, string> = {
    access:
      'Access requires an invitation and sign-in through the specified institution. Reopen your invitation or contact the project team.',
    busy: 'Too many sign-in attempts. Please try again shortly.',
    unavailable: 'Sign-in is temporarily unavailable. Please try again.',
    signin:
      'Sign-in was cancelled, expired, or could not be verified. Please try again.',
  };
  const error = errors[params.get('error') ?? ''];
  return (
    <div className="analytics-page analytics-login flex min-h-screen flex-col bg-gray-50">
      <AnalyticsHeader />
      <main id="analytics-main" tabIndex={-1} className="flex-1">
        <div className="border-b border-gray-200 bg-white px-4 py-8 sm:px-6 lg:px-8">
          <p className="mb-3 text-xs font-semibold uppercase tracking-widest text-gray-500">
            Geospatial Information Network
          </p>
          <h1 className="text-3xl font-semibold leading-tight text-gray-900">
            Sign in to analytics
          </h1>
          <p className="mt-3 max-w-2xl text-base leading-6 text-gray-600">
            Explore how people discover and use the Big Ten Academic Alliance’s
            geospatial resources.
          </p>
        </div>
        <div className="grid max-w-5xl gap-8 px-4 py-10 sm:px-6 lg:grid-cols-5 lg:gap-10 lg:px-8">
          <section
            aria-labelledby="analytics-login-heading"
            className="rounded-lg border border-gray-200 bg-white p-6 lg:col-span-3"
          >
            <h2
              id="analytics-login-heading"
              className="text-xl font-semibold text-gray-900"
            >
              Sign in with your institution
            </h2>
            <p
              id="analytics-signin-help"
              className="mb-6 mt-2 text-sm leading-6 text-gray-600"
            >
              Use your campus account through CILogon. New members need an
              invitation from the project team.
            </p>
            {error && (
              <div
                role="alert"
                className="mb-6 flex items-start gap-3 rounded-md border border-red-200 bg-red-50 p-4 text-sm leading-6 text-red-700"
              >
                <AlertCircle
                  aria-hidden="true"
                  className="mt-1 h-4 w-4 shrink-0"
                />
                <p>{error}</p>
              </div>
            )}
            {params.get('invited') === '1' && (
              <p role="status" className="mb-4">
                Your invitation is ready. Sign in through the institution
                specified in your invitation.
              </p>
            )}
            {params.get('logged_out') === '1' && (
              <p role="status" className="mb-4">
                You are signed out of the Geoportal. Your campus account may
                still be signed in.
              </p>
            )}
            <Form method="post" action="/auth/cilogon/start" reloadDocument>
              <input
                type="hidden"
                name="next"
                value={safeNext(params.get('next'))}
              />
              <button className={`${primaryCtaClass} min-h-11 justify-center`}>
                <LockKeyhole aria-hidden="true" className="h-4 w-4" />
                Sign in with your institution
              </button>
            </Form>
            <p className="mt-5 text-sm leading-6 text-gray-500">
              Your access lasts for 24 hours. Sign out when you’re finished on a
              shared computer.
            </p>
          </section>
          <aside
            aria-labelledby="analytics-access-heading"
            className="py-2 lg:col-span-2"
          >
            <h2
              id="analytics-access-heading"
              className="text-xl font-semibold text-gray-900"
            >
              Access to the reports
            </h2>
            <p className="mt-3 text-sm leading-6 text-gray-600">
              Analytics are available to members and collaborators of the
              Geospatial Information Network who have been invited by the
              project team. Invitations are personal and must not be forwarded.
            </p>
            <p className="mt-4 text-sm leading-6 text-gray-600">
              Need an invitation or help signing in?{' '}
              <a
                href="/feedback"
                className="font-medium text-brand-active underline underline-offset-4 hover:text-brand focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-brand-active"
              >
                Contact the project team
              </a>
              .
            </p>
            <div className="mt-6 border-t border-gray-200 pt-5">
              <a
                href="/"
                className="inline-flex items-center gap-2 text-sm font-medium text-brand-active hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-brand-active"
              >
                Explore the Geoportal{' '}
                <ArrowRight aria-hidden="true" className="h-4 w-4" />
              </a>
            </div>
          </aside>
        </div>
      </main>
      <footer className="bg-brand px-4 py-8 text-white sm:px-6 lg:px-8">
        <div className="flex flex-col gap-6 sm:flex-row sm:items-center sm:justify-between">
          <a
            href="https://gin.btaa.org/"
            className="w-fit rounded-sm focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-white"
          >
            <img
              src="/gin-white.png"
              alt="Big Ten Academic Alliance Geospatial Information Network"
              width="580"
              height="160"
              className="h-auto w-64 max-w-full"
            />
          </a>
          <a
            href="https://gin.btaa.org/"
            className="inline-flex w-fit items-center gap-2 text-sm text-white hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-white"
          >
            About the network{' '}
            <ExternalLink aria-hidden="true" className="h-4 w-4" />
          </a>
        </div>
      </footer>
    </div>
  );
}
