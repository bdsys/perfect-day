"use client";
import { MAX_BYTES, type UploadItem } from "../lib/usePhotoUploadQueue";

const WAITING_TEXT = {
  pause: "Interrupted. Trying again soon.",
  network: "No connection. This photo goes on when you're back online. Keep this page open.",
  busy: "Lots of photos at once, so this one waits its turn. Keep this page open.",
};

/** Photos the person had already: they are not stored a second time. */
const ALREADY_TEXT = {
  library: "Already in your library",
  added: "Already in your library. Added to this entry.",
  entry: "Already on this entry",
};

/** A row per picked photo: waiting, its own progress, Added, or the error with Try again (row
 * 104). An interrupted photo says it goes again by itself; Try now is there for the impatient. */
export function UploadQueueList({ items, onRetry }: { items: UploadItem[]; onRetry: (id: number) => void }) {
  if (items.length === 0) return null;
  return (
    <ul style={{ listStyle: "none", padding: 0, margin: "0.5rem 0 0" }}>
      {items.map((it) => (
        <li key={it.id} style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
          <span>{it.file.name}</span>
          {it.status === "queued" && <span>Waiting…</span>}
          {it.status === "uploading" && (
            <progress value={it.progress} max={1} aria-label={`Uploading ${it.file.name}`} />
          )}
          {it.status === "waiting" && (
            <>
              <span>{WAITING_TEXT[it.waitingFor ?? "pause"]}</span>
              {it.waitingFor !== "busy" && (
                <button type="button" onClick={() => onRetry(it.id)}>
                  Try now
                </button>
              )}
            </>
          )}
          {it.status === "done" && <span>{it.already ? ALREADY_TEXT[it.already] : "Added"}</span>}
          {it.status === "error" && (
            <>
              <span role="alert" style={{ color: "var(--danger)" }}>{it.error}</span>
              {it.file.size <= MAX_BYTES && (
                <button type="button" onClick={() => onRetry(it.id)}>
                  Try again
                </button>
              )}
            </>
          )}
        </li>
      ))}
    </ul>
  );
}
