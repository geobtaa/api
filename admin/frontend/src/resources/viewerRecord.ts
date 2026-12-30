import {
  OgmRecord,
  REFERENCE_URIS,
  type GeoBlacklightSchemaAardvark,
  type ReferenceURI,
} from 'ogm-viewer/lib';

type Link = { url: string; label?: string };
type Choice = { uri: string; name: string; links: Link[] };

// GEOMG preserves labels and ordering for all Distributions. OGM Viewer
// accepts a list only for downloads and needs one URL per other protocol.
export function preparePreview(metadata: GeoBlacklightSchemaAardvark) {
  const references: Record<string, string | Link[]> = JSON.parse(
    metadata.dct_references_s || '{}'
  );
  const choices: Choice[] = [];
  for (const [uri, links] of Object.entries(references)) {
    if (uri === 'http://schema.org/downloadUrl' || !Array.isArray(links))
      continue;
    if (!links.length) {
      delete references[uri];
      continue;
    }
    references[uri] = links[0].url;
    const name = REFERENCE_URIS[uri as ReferenceURI];
    if (links.length > 1 && name) choices.push({ uri, name, links });
  }
  return {
    choices,
    record(selected: Record<string, string>) {
      return new OgmRecord({
        ...metadata,
        dct_references_s: JSON.stringify({ ...references, ...selected }),
      });
    },
  };
}
