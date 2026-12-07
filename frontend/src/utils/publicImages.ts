// Import public artwork through Vite so SSR and hydrated pages use the same
// content-hashed URLs. The original public paths also serve existing links.
const urls = import.meta.glob<string>(
  [
    '/public/*.{png,jpg,svg,ico}',
    '!/public/*featured*.png',
    '/public/icons/*.{svg,png}',
  ],
  { eager: true, import: 'default', query: '?url&no-inline' }
);

export function publicImageUrl(path: string): string {
  return urls['/public' + path] ?? path;
}
