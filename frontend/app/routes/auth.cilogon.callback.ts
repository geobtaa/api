import type { LoaderFunctionArgs } from 'react-router';
import { authPost, finishAuth } from '../lib/application-auth.server';
import { analyticsHeaders } from '../lib/analytics-auth.server';

export const headers = () => analyticsHeaders;
export async function loader({ request }: LoaderFunctionArgs) {
  const params = new URL(request.url).searchParams;
  const response = await authPost(request, 'cilogon/callback', {
    state: params.get('state'),
    code: params.get('code'),
    error: params.get('error'),
  });
  return finishAuth(response);
}
