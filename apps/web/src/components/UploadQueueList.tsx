"use client";
import { MAX_BYTES, type UploadItem } from "../lib/usePhotoUploadQueue";

/** A row per picked photo: waiting, its own progress, Added, or the error with Try again (row 104). */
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
          {it.status === "done" && <span>Added</span>}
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
