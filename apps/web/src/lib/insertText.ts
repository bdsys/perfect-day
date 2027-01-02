/** `text` with `piece` in place of what was between `start` and `end`, and where the cursor goes. */
export function insertText(text: string, start: number, end: number, piece: string): { text: string; caret: number } {
  const before = text.slice(0, start)
  return { text: before + piece + text.slice(end), caret: before.length + piece.length }
}
