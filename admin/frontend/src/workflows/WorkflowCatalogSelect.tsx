import { useEffect, useState } from 'react';
import { SelectControl } from '../ui/controls';
import { request } from '../sets/api';

import { workflowCatalogUrl, type WorkflowEntry } from './catalog';

export function WorkflowCatalogSelect({
  id,
  value,
  onChange,
  disabled,
  legacy,
}: {
  id: string;
  value: string | null;
  onChange: (value: string | null) => void;
  disabled?: boolean;
  legacy?: string;
}) {
  const [options, setOptions] = useState<WorkflowEntry[]>([]);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    request<WorkflowEntry[]>(workflowCatalogUrl)
      .then((items) => {
        if (active) {
          if (Array.isArray(items)) setOptions(items);
          else setError('Workflow choices are unavailable.');
        }
      })
      .catch(() => {
        if (active) setError('Workflow choices are unavailable.');
      });
    return () => {
      active = false;
    };
  }, []);
  const selected = options.find((option) => option.workflow_id === value);
  const labels = new Set<string>();
  const duplicateLabels = new Set<string>();
  for (const option of options) {
    if (labels.has(option.label)) duplicateLabels.add(option.label);
    labels.add(option.label);
  }
  return (
    <>
      <SelectControl
        id={id}
        value={value ?? ''}
        disabled={disabled || !!error}
        onChange={(event) => onChange(event.target.value || null)}
      >
        <option value="">No workflow selected</option>
        {options.map((option) => (
          <option key={option.workflow_id} value={option.workflow_id}>
            {option.label}
            {duplicateLabels.has(option.label) && ` (${option.workflow_id})`}
          </option>
        ))}
      </SelectControl>
      {legacy && !value && <small>Unmatched spreadsheet value: {legacy}</small>}
      {selected?.description && (
        <small className="whitespace-pre-wrap">{selected.description}</small>
      )}
      {selected?.acquisition_mode && (
        <small>Acquisition mode: {selected.acquisition_mode}</small>
      )}
      {error && <small role="alert">{error}</small>}
    </>
  );
}
