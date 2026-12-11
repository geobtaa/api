export const workflowCatalogUrl = '/api/v1/admin/workflow-catalog';

export type WorkflowEntry = {
  workflow_id: string;
  label: string;
  description: string;
  acquisition_mode: string;
};
