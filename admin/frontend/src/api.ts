export const appUrl = (path: string) =>
  import.meta.env.BASE_URL.replace(/\/$/, '') + path;

export interface Page<T> {
  items: T[];
  total: number;
  offset: number;
  limit: number;
}

export class ApiError extends Error {
  constructor(
    message: string,
    public code = 'unavailable',
    public fields: { field: string; message: string }[] = []
  ) {
    super(message);
  }
}

export async function request<T>(
  url: string,
  options?: RequestInit
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(appUrl(url), {
      ...options,
      credentials: 'same-origin',
      headers: { Accept: 'application/json', ...options?.headers },
    });
  } catch {
    throw new ApiError(
      'The API could not be reached. Your changes are still here; retry to confirm the result.'
    );
  }
  if (response.ok) return response.json() as Promise<T>;
  if (response.status === 401)
    throw new ApiError('Sign in to continue.', 'unauthenticated');
  if (response.status === 403) {
    // Only expose reviewed staff guidance. Proxies and authentication errors may
    // contain internal details or information about inaccessible records.
    const detail = await response.json?.().catch(() => null);
    const code = detail?.detail?.code;
    let message =
      'You do not have permission for this action. Ask an administrator to check your catalog access.';
    if (code === 'manifest_disabled')
      message =
        'Batch uploads are disabled. Attach files individually from Assets.';
    else if (code === 'local_only')
      message =
        'This import tool is available only in a local development environment.';
    else if (code === 'asset_access')
      message =
        'Ask an administrator to check your catalog staff role before uploading.';
    else if (url.startsWith('/api/v1/admin/workflow-catalog/'))
      message =
        'Only an administrator can change the workflow catalog. Choose an existing workflow in the Set editor.';
    else if (url.endsWith('/publication'))
      message =
        'Check your access to the selected Resources before publishing. Ask an administrator to review your account if needed.';
    throw new ApiError(message, 'forbidden');
  }
  if (response.status === 404)
    throw new ApiError(
      'This record is unavailable or outside your access.',
      'not_found'
    );
  const body = await response.json().catch(() => ({}));
  const issues = body.detail?.errors ?? body.detail;
  if (Array.isArray(issues) && issues.length) {
    const fields = issues.map(
      (item: { loc: (string | number)[]; msg: string }) => ({
        field: item.loc.slice(1).join('.'),
        message: item.msg,
      })
    );
    throw new ApiError(
      'Check the highlighted fields. Your changes have not been saved.',
      'validation',
      fields
    );
  }
  throw new ApiError(
    body.detail?.message ??
      'The request could not be completed. Retry to confirm the result.',
    body.detail?.code
  );
}
