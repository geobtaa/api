import {
  Form,
  useActionData,
  redirect,
  type ActionFunctionArgs,
} from 'react-router';
import { configured, joinPilot } from '../lib/conversation.server';

export function loader() {
  if (!configured()) throw new Response(null, { status: 404 });
  return null;
}

export async function action({ request }: ActionFunctionArgs) {
  if (request.headers.get('origin') !== new URL(request.url).origin)
    throw new Response(null, { status: 403 });
  const cookie = await joinPilot(
    String((await request.formData()).get('code') || '')
  );
  if (!cookie)
    return { error: 'Check your pilot invitation code and try again.' };
  return redirect('/ask', {
    headers: { 'Set-Cookie': cookie, 'Cache-Control': 'no-store' },
  });
}

export default function Pilot() {
  const result = useActionData<typeof action>();
  return (
    <main className="mx-auto max-w-md p-8 text-gray-900">
      <h1 className="text-2xl font-semibold">Ask the Geoportal</h1>
      <Form method="post" className="mt-6 grid gap-4">
        <label htmlFor="code">Pilot invitation code</label>
        <input
          id="code"
          name="code"
          type="password"
          required
          className="rounded border p-2"
        />
        {result && <p role="alert">{result.error}</p>}
        <button className="rounded bg-brand p-2 text-white">
          Join the pilot
        </button>
      </Form>
    </main>
  );
}
