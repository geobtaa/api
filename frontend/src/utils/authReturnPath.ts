export function safeNext(value: string | null) {
  if (!value || value.length > 2048) return '/analytics';
  try {
    const decoded = decodeURIComponent(value);
    if (
      decoded.includes('\\') ||
      [...decoded].some((character) => character.charCodeAt(0) < 32) ||
      decoded.split(/[/?#]/).some((part) => part === '.' || part === '..')
    )
      return '/analytics';
    const url = new URL(value, 'https://local.invalid');
    if (
      url.origin !== 'https://local.invalid' ||
      !/^\/(?:analytics(?:\/|$)|analytics-reports\/)/.test(
        decodeURIComponent(url.pathname)
      ) ||
      decodeURIComponent(url.pathname).replace(/\/$/, '') === '/analytics/login'
    )
      return '/analytics';
    return url.pathname + url.search;
  } catch {
    return '/analytics';
  }
}
