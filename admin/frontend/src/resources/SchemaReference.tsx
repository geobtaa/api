import { useSearchParams } from 'react-router';
import { Load } from '../sources/SourceBrowse';
import { ActionButton, SelectControl, TextInput } from '../ui/controls';
import { ui } from '../ui/styles';

type Attribute = {
  name: string;
  label: string;
  section: string;
  description: string;
  data_type: string;
  multiple: boolean;
  control: string;
  population: string;
  example: string;
  guidance: string | null;
  choices: string[];
  csv_heading: string | null;
  legacy_csv_heading: string | null;
  csv_example: string | null;
  required_to_publish: boolean;
  ogm_warning: boolean;
};

type Schema = {
  attributes: Attribute[];
  distribution_types: { distribution_type: string; uri: string }[];
};

const filters = {
  'Required to publish': (field: Attribute) => field.required_to_publish,
  'OGM export warnings': (field: Attribute) => field.ogm_warning,
  'Standard CSV': (field: Attribute) => !!field.csv_heading,
  Repeatable: (field: Attribute) =>
    field.multiple || field.control === 'Nested table',
};

function Field({
  field,
  types,
}: {
  field: Attribute;
  types: Schema['distribution_types'];
}) {
  return (
    <details className="group border-b border-border last:border-0">
      <summary className="flex cursor-pointer list-none items-start gap-3 p-4 hover:bg-surface-subtle group-open:bg-surface-subtle">
        <span
          aria-hidden="true"
          className="font-semibold text-active group-open:rotate-90"
        >
          ›
        </span>
        <span className="grid min-w-0 flex-1 gap-2 text-sm leading-6 md:grid-cols-[minmax(0,2fr)_minmax(0,3fr)_11rem] md:gap-6">
          <span>
            <strong>{field.label}</strong>
            <code className={ui.code}>{field.name}</code>
          </span>
          <span className="text-text-secondary">{field.description}</span>
          <span className="flex flex-wrap items-start gap-1 md:justify-end">
            {field.required_to_publish && (
              <span className={ui.activeBadge}>Required to publish</span>
            )}
            {field.ogm_warning && (
              <span className={ui.badge}>OGM export check</span>
            )}
          </span>
        </span>
      </summary>
      <div className="px-5 py-4 text-sm leading-6 sm:pl-9">
        {field.guidance && <p>{field.guidance}</p>}
        <dl className={ui.definitionList}>
          <div>
            <dt>Example value</dt>
            <dd>
              <code>{field.example}</code>
            </dd>
          </div>
          <div>
            <dt>Data type</dt>
            <dd>
              {field.data_type} ·{' '}
              {filters.Repeatable(field) ? 'Repeatable' : 'Single value'}
            </dd>
          </div>
          <div>
            <dt>Entry</dt>
            <dd>
              {field.population} · {field.control}
            </dd>
          </div>
          {!!field.choices.length && (
            <div>
              <dt>Vocabulary</dt>
              <dd>{field.choices.join(' · ')}</dd>
            </div>
          )}
          <div>
            <dt>Resource CSV</dt>
            <dd>
              {field.csv_heading ? (
                <>
                  Standard heading <strong>{field.csv_heading}</strong>
                  {field.multiple && (
                    <div>
                      Example cell <code>{field.csv_example}</code>
                    </div>
                  )}
                  {field.legacy_csv_heading &&
                    field.legacy_csv_heading !== field.csv_heading && (
                      <div>
                        Also accepts <strong>{field.legacy_csv_heading}</strong>
                      </div>
                    )}
                </>
              ) : (
                'Excluded from the standard Resource CSV'
              )}
            </dd>
          </div>
        </dl>
        {field.name === 'dct_references_s' && (
          <>
            <h3>Distribution types and OGM keys</h3>
            <dl className={ui.definitionList}>
              {types.map((type) => (
                <div key={type.uri}>
                  <dt>{type.distribution_type}</dt>
                  <dd>
                    <code>{type.uri}</code>
                  </dd>
                </div>
              ))}
            </dl>
          </>
        )}
      </div>
    </details>
  );
}

function Guide({ attributes, distribution_types }: Schema) {
  const [params, setParams] = useSearchParams();
  const sections = [...new Set(attributes.map((field) => field.section))];
  const query = params.get('q') ?? '';
  const requestedSection = params.get('section') ?? '';
  const section = sections.includes(requestedSection) ? requestedSection : '';
  const filter = params.get('filter') ?? '';
  const check = Object.entries(filters).find(
    ([label]) => label === filter
  )?.[1];
  function change(name: string, value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(name, value);
    else next.delete(name);
    setParams(next, { replace: true });
  }
  const matches = attributes.filter((field) => {
    if (section && field.section !== section) return false;
    if (check && !check(field)) return false;
    const text = [
      field.label,
      field.name,
      field.description,
      field.csv_heading,
      field.legacy_csv_heading,
      field.guidance,
      field.section,
      field.example,
      field.data_type,
      ...field.choices,
      ...(field.name === 'dct_references_s'
        ? distribution_types.flatMap((t) => [t.distribution_type, t.uri])
        : []),
    ]
      .join(' ')
      .toLowerCase();
    return text.includes(query.trim().toLowerCase());
  });

  return (
    <>
      <p className={ui.intro}>
        Publishing requires{' '}
        {new Intl.ListFormat('en').format(
          attributes
            .filter((field) => field.required_to_publish)
            .map((field) => field.label)
        )}
        . OGM export warnings highlight missing or unusual values in the
        Aardvark preview. They don’t prevent saving a draft.
      </p>
      <div
        className={
          ui.panel +
          ' grid items-end gap-4 sm:grid-cols-2 lg:grid-cols-[2fr_1fr_1fr_auto]'
        }
      >
        <label className={ui.field + ' sm:col-span-2 lg:col-span-1'}>
          Search attributes
          <TextInput
            type="search"
            placeholder="Field name, CSV heading or keyword"
            value={query}
            onChange={(event) => change('q', event.target.value)}
          />
        </label>
        <label className={ui.field}>
          Section
          <SelectControl
            value={section}
            onChange={(event) => change('section', event.target.value)}
          >
            <option value="">All sections</option>
            {sections.map((name) => (
              <option key={name}>{name}</option>
            ))}
          </SelectControl>
        </label>
        <label className={ui.field}>
          Show
          <SelectControl
            value={filter}
            onChange={(event) => change('filter', event.target.value)}
          >
            <option value="">All attributes</option>
            {Object.keys(filters).map((name) => (
              <option key={name}>{name}</option>
            ))}
          </SelectControl>
        </label>
        <ActionButton onClick={() => setParams({}, { replace: true })}>
          Reset filters
        </ActionButton>
      </div>
      <p className="my-5 text-sm text-text-secondary" role="status">
        {matches.length} of {attributes.length} attributes
      </p>
      {!matches.length && (
        <p className={ui.notice}>
          No matching attributes. Try a shorter search or reset the filters.
        </p>
      )}
      {sections.map((name) => {
        const fields = matches.filter((field) => field.section === name);
        if (!fields.length) return null;
        return (
          <section key={name} className="mb-7">
            <h2 className="mb-2 text-lg">{name}</h2>
            <div className="rounded-lg border border-border bg-surface shadow-xs">
              {fields.map((field) => (
                <Field
                  key={field.name}
                  field={field}
                  types={distribution_types}
                />
              ))}
            </div>
          </section>
        );
      })}
    </>
  );
}

export function SchemaReference() {
  return (
    <main id="main-content" className={ui.page + ' max-w-6xl'}>
      <p className={ui.kicker}>GeoBTAA Resource Metadata Profile v2</p>
      <h1>Resource schema</h1>
      <Load<Schema> url="/api/v1/admin/contracts/resources/schema">
        {(schema) => <Guide {...schema} />}
      </Load>
    </main>
  );
}
