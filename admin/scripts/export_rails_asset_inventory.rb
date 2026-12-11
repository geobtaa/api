# Run with the GeoBlacklight Admin Rails runner. Output is JSON Lines.
Asset.unscoped.includes(:parent).find_each do |asset|
  file = asset.file
  url = file && asset.full_file_url
  parent = asset.parent
  owns_reference = parent && url && !parent.document_distributions.exists?(url: url)
  if owns_reference && parent.respond_to?(:document_downloads)
    owns_reference = parent.document_downloads.none? { |d| [d.try(:url), d.try(:value)].include?(url) }
  end
  derivatives = (asset.file_derivatives || {}).keys.to_h do |name|
    [name, URI.join(url, asset.file_url(name)).to_s]
  end
  puts JSON.generate(id: asset.id, friendly_id: asset.friendlier_id,
    resource_id: asset.parent&.friendlier_id, title: asset.title, label: asset.label,
    reference_type: asset.dct_references_uri_key, thumbnail: asset.thumbnail,
    position: asset.position, created_at: asset.created_at.iso8601,
    derivatives: derivatives, owns_reference: owns_reference, url: url, metadata: file&.metadata, exists: file && file.exists?)
end
