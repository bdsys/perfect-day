/**
 * GeoNames' data is CC BY 4.0: credit with a link where its place names are
 * shown (https://www.geonames.org/export/). Shown next to a photo place's town (row 89).
 */
export function GeoNamesCredit() {
  return (
    <a
      href="https://www.geonames.org/"
      target="_blank"
      rel="noopener noreferrer"
      style={{ fontSize: '0.75rem', color: 'var(--text-muted)' }}
    >
      Place names: GeoNames
    </a>
  )
}
