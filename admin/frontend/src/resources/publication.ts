export const publicationActions = {
  draft: 'Move to draft',
  unpublished: 'Unpublish',
  published: 'Publish',
};
export type PublicationState = keyof typeof publicationActions;
