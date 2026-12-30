/** Putting one photo on the person's own device: the share sheet on an iPhone, else a download. */

const EXTENSIONS: Record<string, string> = {
  'image/jpeg': 'jpg',
  'image/png': 'png',
  'image/webp': 'webp',
  'image/gif': 'gif',
  'image/avif': 'avif',
  'image/heic': 'heic',
  'image/heif': 'heif',
}

/** "photo-2026-12-20.jpg": the day at most, never whose diary it came from. */
export function photoFile(blob: Blob, day?: string | null): File {
  const name = day ? `photo-${day.slice(0, 10)}` : 'photo'
  return new File([blob], `${name}.${EXTENSIONS[blob.type] ?? 'jpg'}`, { type: blob.type || 'image/jpeg' })
}

/**
 * Whether saving goes through the share sheet: only on iPhone and iPad, whose sheet has
 * "Save Image" (into Photos) while a download lands in Files. Android's sheet only lists
 * apps to send to, and a download there shows up in the gallery.
 */
export function savesByShareSheet(...files: File[]): boolean {
  return isAppleTouch() && typeof navigator.share === 'function' && !!navigator.canShare?.({ files })
}

export function isAppleTouch(): boolean {
  const { userAgent, maxTouchPoints } = navigator
  // An iPad says it is a Mac; no Mac has a touch screen.
  return /iPhone|iPad|iPod/.test(userAgent) || (/Macintosh/.test(userAgent) && maxTouchPoints > 1)
}

export function downloadFile(file: File) {
  const url = URL.createObjectURL(file)
  const a = document.createElement('a')
  a.href = url
  a.download = file.name
  document.body.appendChild(a)
  a.click()
  a.remove()
  // Not at once: Safari reads the address after the click returns.
  setTimeout(() => URL.revokeObjectURL(url), 60_000)
}
