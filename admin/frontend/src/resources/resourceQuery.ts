export type Clause = {
  op: 'AND' | 'OR' | 'NOT';
  f: string;
  q?: string;
  exact?: boolean;
  from?: string;
  to?: string;
};

export const ranges = [
  'year_range',
  'date_accessioned',
  'date_created',
  'date_retired',
  'last_harvested',
];
export const booleans = ['georeferenced', 'map_overlay', 'is_harvested'];

export function filled(row: Clause) {
  return !!(
    row.from ||
    row.to ||
    row.q?.trim() ||
    (row.exact && row.f === 'source')
  );
}

// Old links from Sources, Sets and imports still use the original facet map.
// Convert them only for display/editing. Paging and exports keep the applied URL.
export function readClauses(filters: string): Clause[] {
  const rows: Clause[] = [];
  try {
    const parsed = JSON.parse(filters || '{}');
    for (const [f, value] of Object.entries(parsed)) {
      if (f === 'adv_q') {
        if (Array.isArray(value)) rows.push(...value);
        continue;
      }
      type Selection = {
        include?: string[];
        exclude?: string[];
        operator?: string;
        from?: string;
        to?: string;
      };
      const selection: Selection = Array.isArray(value)
        ? { include: value }
        : (value as Selection);
      if (selection.from || selection.to) {
        rows.push({ op: 'AND', f, from: selection.from, to: selection.to });
        continue;
      }
      function add(op: Clause['op'], q: string) {
        rows.push(
          ranges.includes(f)
            ? { op, f, from: q, to: q }
            : { op, f, q, exact: true }
        );
      }
      selection.include?.forEach((q, i) =>
        add(i && selection.operator !== 'and' ? 'OR' : 'AND', q)
      );
      selection.exclude?.forEach((q) => add('NOT', q));
    }
    if (
      rows.every(
        (row) =>
          typeof row.f === 'string' &&
          ['AND', 'OR', 'NOT'].includes(row.op) &&
          [row.q, row.from, row.to].every(
            (value) => value === undefined || typeof value === 'string'
          ) &&
          filled(row)
      )
    )
      return rows;
  } catch {
    // Leave validation to the API and offer Clear all for malformed links.
  }
  return [];
}

export function writeClauses(rows: Clause[]) {
  const adv_q = rows.filter(filled).map(({ op, f, q, exact, from, to }) => ({
    op,
    f,
    ...(ranges.includes(f)
      ? { ...(from && { from }), ...(to && { to }) }
      : { q: exact ? q : q?.trim(), ...(exact && { exact: true }) }),
  }));
  return adv_q.length ? JSON.stringify({ adv_q }) : '';
}

// OR extends the preceding positive group, even across intervening NOTs.
// Suggestions ignore the whole group being edited, including an empty new OR.
export function suggestionContext(rows: Clause[], index: number) {
  let group = 0;
  const groups = rows.map((row, i) => {
    if (row.op === 'NOT' || (i !== index && !filled(row))) return null;
    if (!group || row.op === 'AND') group++;
    return group;
  });
  return writeClauses(
    rows.filter(
      (_, i) =>
        i !== index && (groups[index] === null || groups[i] !== groups[index])
    )
  );
}

export function removeClause<T extends Clause>(rows: T[], index: number): T[] {
  const next = rows.filter((_, i) => i !== index);
  // Keep A AND (B OR C) as A AND C when B is removed.
  if (rows[index].op === 'AND') {
    const sibling = next.findIndex((row, i) => i >= index && row.op !== 'NOT');
    if (next[sibling]?.op === 'OR')
      next[sibling] = { ...next[sibling], op: 'AND' };
  }
  return next;
}
