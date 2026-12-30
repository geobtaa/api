import { useEffect, useRef, useState } from 'react';
import { ui } from '../ui/styles';
import { mutate, errorMessage, type Asset, type Options } from './api';
import { AssetPreview } from './AssetPreview';
import { fileSize, originalFileUrl } from './files';
export function AssetDetails({
  asset,
  options,
  refresh,
}: {
  asset: Asset;
  options: Options;
  refresh: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [inspecting, setInspecting] = useState(false);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [remove, setRemove] = useState(false);
  useEffect(() => {
    if (inspecting) dialog.current?.showModal();
  }, [inspecting]);
  const file = originalFileUrl(asset);
  const deletedSet =
    asset.set_id !== null &&
    options.deleted_inbox_set_ids?.includes(asset.set_id);
  const deletedInbox = asset.resource_id === null && deletedSet;
  const canEdit =
    asset.asset_id !== null &&
    ((asset.set_id === null && options.personal_inbox) ||
      deletedSet ||
      options.sets.some((s) => s.set_id === asset.set_id));
  async function save(data: FormData) {
    setBusy(true);
    setMessage('');
    try {
      await mutate(
        '/' + asset.asset_id,
        {
          title: data.get('title'),
          label: data.get('label') || null,
          resource_id: data.get('resource_id') || null,
          reference_type: data.get('type') || null,
          thumbnail: data.has('thumbnail'),
          revision: asset.revision,
          remove,
        },
        'PATCH'
      );
      setMessage('Saved.');
      refresh();
    } catch (e) {
      setMessage(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <button
        className="asset-details-button"
        onClick={() => {
          setRemove(false);
          setMessage('');
          setInspecting(true);
        }}
        aria-label={(canEdit ? 'Manage ' : 'Details for ') + asset.filename}
      >
        {canEdit ? 'Manage' : 'Details'}
      </button>
      {inspecting && (
        <dialog
          ref={dialog}
          onClose={() => setInspecting(false)}
          aria-label={'File details for ' + asset.filename}
          className="asset-dialog"
        >
          <header>
            <h2>{canEdit ? 'Manage asset' : 'File details'}</h2>
            <button
              className="asset-details-button"
              onClick={() => dialog.current?.close()}
            >
              Close
            </button>
          </header>
          <AssetPreview asset={asset} />
          <h3>{asset.title || asset.filename}</h3>
          {file && (
            <a className="asset-open" href={file}>
              Open original <span aria-hidden="true">↗</span>
            </a>
          )}
          {asset.asset_id === null && (
            <p>
              Manage this attachment in GeoBlacklight Admin while the Kithe
              Bridge supplies it to GEOMG.
            </p>
          )}
          {canEdit && (
            <form
              key={asset.revision}
              onSubmit={(e) => {
                e.preventDefault();
                void save(new FormData(e.currentTarget));
              }}
            >
              <fieldset disabled={busy} className={ui.fieldGrid}>
                <label className={ui.field}>
                  Title
                  <input
                    name="title"
                    className={ui.input}
                    required
                    maxLength={500}
                    defaultValue={asset.title}
                  />
                </label>
                <label className={ui.field}>
                  Display label
                  <input
                    name="label"
                    className={ui.input}
                    maxLength={255}
                    defaultValue={asset.label ?? ''}
                  />
                </label>
                <label className={ui.field}>
                  Attach to Resource ID
                  <input
                    name="resource_id"
                    required={deletedInbox && !remove}
                    className={ui.input}
                    defaultValue={asset.resource_id ?? ''}
                  />
                  <small>
                    {deletedInbox
                      ? 'This Set was deleted. Attach the file to a Resource or delete the file.'
                      : 'Leave empty to keep this file in the private inbox.'}
                  </small>
                </label>
                <label className={ui.field}>
                  Reference type
                  <select name="type" defaultValue={asset.reference_type ?? ''}>
                    <option value="">Unspecified</option>
                    {asset.reference_type &&
                      !options.types.includes(asset.reference_type) && (
                        <option>{asset.reference_type}</option>
                      )}

                    {options.types.map((t) => (
                      <option key={t}>{t}</option>
                    ))}
                  </select>
                </label>
                <label>
                  <input
                    name="thumbnail"
                    type="checkbox"
                    defaultChecked={asset.thumbnail}
                  />{' '}
                  Use as thumbnail
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={remove}
                    onChange={(e) => setRemove(e.target.checked)}
                  />{' '}
                  Delete asset
                </label>
                <button className={ui.primary}>
                  {remove ? 'Confirm deletion' : 'Save asset'}
                </button>
              </fieldset>
            </form>
          )}
          <p role="status">{message}</p>
          <dl className="asset-facts">
            {Object.entries({
              Filename: asset.filename,
              Format: asset.media_type,
              Size: fileSize(asset.byte_count),
              Resource: asset.resource_id,
              'Display label': asset.label,
              'Reference type': asset.reference_type,
              'File key': asset.asset_id,
              'Legacy ID': asset.legacy_id,
              'Friendly ID': asset.friendly_id,
              'Original URL': asset.original_url,
              Integrity: asset.integrity,
              Position: asset.position,
              ...Object.fromEntries(
                Object.entries(asset.checksums).map(([k, v]) => [
                  k.toUpperCase(),
                  v,
                ])
              ),
            })
              .filter(([, value]) => value != null && value !== '')
              .map(([name, value]) => (
                <div key={name}>
                  <dt>{name}</dt>
                  <dd>{value}</dd>
                </div>
              ))}
          </dl>
        </dialog>
      )}
    </>
  );
}
