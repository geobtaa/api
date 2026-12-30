import { appUrl } from '../api';
import { ui } from '../ui/styles';

export function DistributionExport({
  scope,
  className = ui.secondary,
  children = 'Export Distributions CSV',
  onClick,
}: {
  scope: Record<string, string> | URLSearchParams;
  className?: string;
  children?: string;
  onClick?: () => void;
}) {
  const query = new URLSearchParams(scope).toString();
  return (
    <a
      className={className}
      href={appUrl(
        '/api/v1/admin/resources/csv/distributions/export' +
          (query ? '?' + query : '')
      )}
      onClick={onClick}
    >
      {children}
    </a>
  );
}
