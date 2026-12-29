import { useState } from 'react';
import { ActionButton, TextInput } from '../ui/controls';
import { ui } from '../ui/styles';

export type AccessLink = { institution_code: string; access_url: string };
export function AccessLinks({
  rows,
  change,
}: {
  rows: AccessLink[];
  change: (rows: AccessLink[]) => void;
}) {
  const [error, setError] = useState('');
  const header = 'institution_code,access_url';
  const csv = [
    header,
    ...rows.map(({ institution_code, access_url }) =>
      [institution_code, access_url]
        .map((x) => '"' + x.replaceAll('"', '""') + '"')
        .join(',')
    ),
  ].join('\r\n');
  async function read(file: File) {
    try {
      const [first, ...lines] = (await file.text()).trimEnd().split(/\r?\n/);
      if (first !== header || lines.length > 1000 || !lines.length)
        throw Error();
      const parsed = lines.map((line) => {
        const match =
          /^(?:"([A-Za-z0-9._-]+)"|([A-Za-z0-9._-]+)),(?:"(https?:\/\/[^"\s]+)"|(https?:\/\/[^,\s"]+))$/.exec(
            line
          );
        if (!match) throw Error();
        return {
          institution_code: match[1] || match[2],
          access_url: match[3] || match[4],
        };
      });
      if (new Set(parsed.map((x) => x.institution_code)).size !== parsed.length)
        throw Error();
      change(parsed);
      setError('');
    } catch {
      setError(
        'Use institution_code,access_url with one HTTP(S) link per institution. Your links are unchanged.'
      );
    }
  }
  return (
    <div className="mt-5 grid gap-2">
      <h3>Access Links</h3>
      {rows.map((row, index) => (
        <div key={index} className="flex gap-2">
          {(['institution_code', 'access_url'] as const).map((key) => (
            <TextInput
              key={key}
              id={`resource-field-access_links.${index}.${key}`}
              aria-label={
                (key === 'institution_code'
                  ? 'Institution code '
                  : 'Access URL ') +
                (index + 1)
              }
              value={row[key]}
              onChange={(event) =>
                change(
                  rows.map((old, i) =>
                    i === index ? { ...old, [key]: event.target.value } : old
                  )
                )
              }
            />
          ))}
          <ActionButton
            type="button"
            className={ui.secondary}
            onClick={() => change(rows.filter((_, i) => i !== index))}
          >
            Remove link
          </ActionButton>
        </div>
      ))}
      <ActionButton
        type="button"
        className={ui.secondary}
        onClick={() =>
          change([...rows, { institution_code: '', access_url: '' }])
        }
      >
        Add Access Link
      </ActionButton>
      <a
        download="access-links.csv"
        className={ui.textAction}
        href={'data:text/csv;charset=utf-8,' + encodeURIComponent(csv)}
      >
        Export Access Links CSV
      </a>
      <label>
        Replace links from CSV for this Resource. Review before saving.
        <input
          type="file"
          accept=".csv"
          onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) void read(file);
            event.target.value = '';
          }}
        />
      </label>
      {error && <p role="alert">{error}</p>}
    </div>
  );
}
