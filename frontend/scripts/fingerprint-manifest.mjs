// Vite emits the imported icon files. Use the same URLs in the install manifest.
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { basename, extname, join } from 'node:path';

const client = 'build/client';
const manifestPath = join(client, 'manifest.webmanifest');
const manifest = JSON.parse(await readFile(manifestPath, 'utf8'));
const assets = await readdir(join(client, 'assets'));
for (const icon of manifest.icons) {
  const ext = extname(icon.src);
  const stem = basename(icon.src, ext);
  const matches = assets.filter(
    (file) => file.startsWith(stem + '-') && file.endsWith(ext)
  );
  if (matches.length !== 1)
    throw new Error('Missing or ambiguous built icon for ' + icon.src);
  icon.src = '/assets/' + matches[0];
}
await writeFile(manifestPath, JSON.stringify(manifest, null, 2) + '\n');
