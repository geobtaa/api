import { redirect, type LoaderFunctionArgs } from 'react-router';
import {
  authPost,
  loginError,
  responseHeaders,
} from '../lib/application-auth.server';
import { analyticsHeaders } from '../lib/analytics-auth.server';

export const headers = () => analyticsHeaders;
export async function loader({ request }: LoaderFunctionArgs) {
  const token = new URL(request.url).searchParams.get('token');
  const response = await authPost(request, 'invite', { token });
  if (!response.ok) return loginError(response);
  return redirect('/analytics/login?invited=1', {
    status: 303,
    headers: responseHeaders(response),
  });
}
