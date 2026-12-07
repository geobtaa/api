// Bundle the dashboard's existing TypeScript adapters for the monthly cron job.
// JSON is read from the staged generation when the resulting program runs.
import { build } from 'esbuild';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const frontend = fileURLToPath(new URL('../', import.meta.url));
await build({
  absWorkingDir: frontend,
  stdin: {
    contents: `
      const { writeFileSync } = require('node:fs');
      const { analyticsSnapshot } = require('./app/lib/analytics-data.server.ts');
      writeFileSync(process.argv[3], JSON.stringify(analyticsSnapshot), { flag: 'wx', mode: 0o600 });
    `,
    resolveDir: frontend,
  },
  bundle: true,
  platform: 'node',
  format: 'cjs',
  outfile: process.argv[2],
  plugins: [
    {
      name: 'monthly-inputs',
      setup(build) {
        build.onResolve({ filter: /\.json$/ }, (args) => {
          const name = path.relative(
            frontend,
            path.resolve(args.resolveDir, args.path)
          );
          if (
            name.startsWith('src/data/analytics/') ||
            name === 'private-analytics-reports/manifest.json'
          )
            return { path: name, namespace: 'snapshot-json' };
        });
        build.onLoad({ filter: /.*/, namespace: 'snapshot-json' }, (args) => ({
          contents: `module.exports = require(require('node:path').resolve(process.argv[2], ${JSON.stringify(args.path)}));`,
        }));
      },
    },
  ],
});
