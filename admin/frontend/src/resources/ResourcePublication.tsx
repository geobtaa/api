import { ActionButton } from '../ui/controls';
import { ui } from '../ui/styles';
import type { ResourceDetailData } from './ResourceEditor';

import { publicationActions, type PublicationState } from './publication';

const projectionMessages = {
  pending: 'Updating the Geoportal…',
  live: 'Live on the Geoportal',
  removed: 'Removed from the Geoportal',
};

export function ResourcePublication({
  item,
  dirty,
  disabled,
  change,
}: {
  item: ResourceDetailData;
  dirty: boolean;
  disabled: boolean;
  change: (target: PublicationState) => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-3 border-b border-border px-4 py-3 text-sm">
      <span className="font-semibold">Publication</span>
      <span
        className={
          item.publication_state === 'published' ? ui.activeBadge : ui.badge
        }
      >
        {item.publication_state}
      </span>
      <span className="text-text-secondary" aria-live="polite">
        {item.publication_blocker ||
          (dirty
            ? 'Save your changes first.'
            : item.projection_status &&
              projectionMessages[item.projection_status])}
      </span>
      <div className="ml-auto flex flex-wrap gap-2">
        {item.publication_targets?.map((target) => (
          <ActionButton
            type="button"
            key={target}
            className={target === 'published' ? ui.primary : ui.secondary}
            disabled={disabled || dirty}
            onClick={() => change(target)}
          >
            {publicationActions[target]}
          </ActionButton>
        ))}
      </div>
    </div>
  );
}
