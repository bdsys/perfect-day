/** Names and places in a draft that the checker didn't find in its facts. Nothing when there are none. */
export function WordsToCheck({ words }: { words: string[] | null }) {
  if (!words || words.length === 0) return null
  return (
    <div style={{
      background: 'var(--draft-bg)',
      border: '1px solid var(--warn-border)',
      borderRadius: 6,
      padding: '0.75rem 1rem',
      marginBottom: '1rem',
      fontSize: '0.875rem',
      color: 'var(--draft-text)',
      overflowWrap: 'anywhere',
    }}>
      <strong>⚠ Verify before publishing:</strong> This draft mentions{' '}
      <strong>{words.join(', ')}</strong>. Make sure these match
      what actually happened before publishing.
    </div>
  )
}
