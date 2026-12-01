import { readFile, realpath } from 'node:fs/promises';
import path from 'node:path';
import { analyticsSnapshot } from './analytics-data.server';

let cached:
  { generation: string; snapshot: typeof analyticsSnapshot } | undefined;

async function generationPath() {
  const root = process.env.ANALYTICS_DASHBOARD_ROOT;
  if (!root) return undefined;
  try {
    return await realpath(path.join(root, 'delivery', 'current'));
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return undefined;
    throw error;
  }
}

export async function publishedSnapshot() {
  const generation = await generationPath();
  if (!generation) return analyticsSnapshot;
  if (cached?.generation === generation) return cached.snapshot;
  const snapshot = JSON.parse(
    await readFile(path.join(generation, 'snapshot.json'), 'utf8')
  );
  cached = { generation, snapshot };
  return snapshot;
}

export async function publishedDownload(resource: string) {
  const generation = await generationPath();
  if (generation) {
    const file =
      resource === 'manifest.json'
        ? path.join(generation, 'private-analytics-reports', resource)
        : path.join(
            process.env.ANALYTICS_DASHBOARD_ROOT!,
            'delivery',
            'downloads',
            resource
          );
    try {
      return await readFile(file);
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error;
    }
  }
  return readFile(path.resolve('private-analytics-reports', resource));
}
