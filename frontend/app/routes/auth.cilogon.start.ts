import type { ActionFunctionArgs } from 'react-router';
import {
  authPost,
  checkOrigin,
  finishAuth,
} from '../lib/application-auth.server';
import { analyticsHeaders, safeNext } from '../lib/analytics-auth.server';

export const headers = () => analyticsHeaders;
export async function action({ request }: ActionFunctionArgs) {
  checkOrigin(request);
  const form = await request.formData();
  const next = safeNext(String(form.get('next') ?? ''));
  return finishAuth(await authPost(request, 'cilogon/start', { next }), true);
}
