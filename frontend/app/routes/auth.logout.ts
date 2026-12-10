import { redirect, type ActionFunctionArgs } from 'react-router';
import {
  authPost,
  checkOrigin,
  loginError,
  responseHeaders,
} from '../lib/application-auth.server';
import { analyticsHeaders } from '../lib/analytics-auth.server';

export const headers = () => analyticsHeaders;
export async function action({ request }: ActionFunctionArgs) {
  checkOrigin(request);
  const response = await authPost(request, 'logout', {});
  if (!response.ok) return loginError(response);
  return redirect('/analytics/login?logged_out=1', {
    status: 303,
    headers: responseHeaders(response),
  });
}
