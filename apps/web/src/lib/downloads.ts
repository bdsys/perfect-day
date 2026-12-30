export const DOWNLOAD_RUNNING = 'Another download of yours is still running. Try again when it is done.'

/** The browser came back to the Photos page without its zip file: why. */
export function downloadProblem(why: string | null): string | null {
  if (!why) return null
  return why === 'busy' ? DOWNLOAD_RUNNING : 'That download didn’t start. Tick the photos and try again.'
}
