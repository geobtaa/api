import { appUrl } from '../api';

export function withReport(message: string, url?: string) {
  if (!url) return message;
  return (
    <>
      {message}{' '}
      <a download href={appUrl(url)}>
        Download all excluded Resources and next steps (CSV)
      </a>
    </>
  );
}
