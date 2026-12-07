"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, type Entry, type Photo } from "../lib/api";
import { PhotoThumbnail } from "./PhotoThumbnail";
import LimitNote from "./LimitNote";
import { PHOTO_LIMIT_NOTE, limitMessage } from "../lib/plan";
import { useLatest } from "../lib/useLatest";

const MAX_CONCURRENT = 3;
const MAX_BYTES = 52428800; // 50 MB, the API's limit
const TOO_BIG = "This photo is over 50 MB.";

function friendlyUploadError(e: unknown): string {
  const limit = limitMessage(e);
  if (limit) return limit;
  if (e instanceof ApiError) {
    if (e.status === 413 || e.code === "size_exceeds_limit") return TOO_BIG;
    if (e.status === 415 || e.code === "unsupported_mime") return "This file isn't a photo we can use.";
    if (e.status === 401 || e.code === "unauthorized") return "You've been signed out. Sign in again and try.";
  } else if (e instanceof Error && e.message === "upload network error") {
    return "The upload didn't finish. Check your connection and try again.";
  }
  return "Couldn't add this photo.";
}

interface Props {
  entry: Entry;
  onChanged: (entry: Entry) => void;
  /** Slot for the "From Google Photos" option (the entry page passes <GooglePhotosPick />). */
  googlePhotos?: React.ReactNode;
  /** How many more photos the entry may take; null means no limit. */
  room?: number | null;
}

type Item = {
  id: number;
  file: File;
  status: "queued" | "uploading" | "done" | "error";
  progress: number;
  error?: string;
};

export function AddPhotos({ entry, onChanged, googlePhotos, room = null }: Props) {
  const full = room === 0;
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<Item[]>([]);
  const [library, setLibrary] = useState<Photo[] | null>(null);
  const [libraryError, setLibraryError] = useState<string | null>(null);
  const [attachedNow, setAttachedNow] = useState<Set<string>>(new Set());
  const [attachError, setAttachError] = useState<string | null>(null);
  const nextId = useRef(1);
  const entryRef = useLatest(entry);
  const onChangedRef = useLatest(onChanged);
  const filesRef = useRef(new Map<number, File>());
  // Uploaded photo per row: Try again after a failed attach re-attaches instead of re-uploading.
  const photoIdsRef = useRef(new Map<number, string>());

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    api.photos
      .listForUser(entry.entry_date)
      .then((p) => {
        if (cancelled) return;
        setLibrary(p);
        setLibraryError(null);
      })
      .catch((e) => {
        if (!cancelled) setLibraryError(e instanceof Error ? e.message : "Failed to load your library");
      });
    return () => {
      cancelled = true;
    };
    // Reload only when the panel opens (or the date changes), not on every attach.
  }, [open, entry.entry_date]);

  const patch = useCallback((id: number, change: Partial<Item>) => {
    setItems((prev) => prev.map((it) => (it.id === id ? { ...it, ...change } : it)));
  }, []);

  // One queue and one pool for the whole component, so at most MAX_CONCURRENT
  // uploads run at once no matter how many picks or retries happen.
  const queueRef = useRef<number[]>([]);
  const activeRef = useRef(0);
  const activeIdsRef = useRef<Set<number>>(new Set());
  const anyDoneRef = useRef(false);

  const pump = useCallback(() => {
    while (activeRef.current < MAX_CONCURRENT && queueRef.current.length > 0) {
      const id = queueRef.current.shift()!;
      const file = filesRef.current.get(id)!;
      activeRef.current++;
      activeIdsRef.current.add(id);
      patch(id, { status: "uploading", progress: 0, error: undefined });
      void (async () => {
        try {
          let photoId = photoIdsRef.current.get(id);
          if (!photoId) {
            const photo = await api.photos.upload(file, (p) => patch(id, { progress: p }));
            photoId = photo.id;
            photoIdsRef.current.set(id, photoId);
          }
          await api.photos.attachToEntry(entryRef.current.id, photoId);
          anyDoneRef.current = true;
          filesRef.current.delete(id);
          photoIdsRef.current.delete(id);
          patch(id, { status: "done", progress: 1 });
        } catch (e) {
          // The remembered photo is gone: the next Try again must upload afresh.
          if (e instanceof ApiError && e.status === 404 && e.code === "photo_not_found") {
            photoIdsRef.current.delete(id);
          }
          patch(id, { status: "error", error: friendlyUploadError(e) });
        } finally {
          activeRef.current--;
          activeIdsRef.current.delete(id);
          pump();
          if (activeRef.current === 0 && queueRef.current.length === 0 && anyDoneRef.current) {
            anyDoneRef.current = false;
            try {
              onChangedRef.current(await api.entries.get(entryRef.current.id));
            } catch {
              /* the photos are attached; the strip refreshes on next load */
            }
          }
        }
      })();
    }
  }, [patch, entryRef, onChangedRef]);

  const enqueue = useCallback(
    (ids: number[]) => {
      // A photo already waiting or uploading must not be queued a second time.
      for (const id of ids) {
        if (!queueRef.current.includes(id) && !activeIdsRef.current.has(id)) queueRef.current.push(id);
      }
      pump();
    },
    [pump],
  );

  function handleFiles(e: React.ChangeEvent<HTMLInputElement>) {
    const input = e.target;
    const files = Array.from(input.files ?? []);
    input.value = "";
    if (files.length === 0) return;
    const toUpload: number[] = [];
    const added: Item[] = files.map((file) => {
      const id = nextId.current++;
      if (file.size > MAX_BYTES) return { id, file, status: "error", progress: 0, error: TOO_BIG };
      filesRef.current.set(id, file);
      toUpload.push(id);
      return { id, file, status: "queued", progress: 0 };
    });
    setItems((prev) => [...prev, ...added]);
    enqueue(toUpload);
  }

  async function attachFromLibrary(photoId: string) {
    setAttachError(null);
    try {
      await api.photos.attachToEntry(entry.id, photoId);
      setAttachedNow((prev) => new Set(prev).add(photoId));
      onChanged(await api.entries.get(entry.id));
    } catch (e) {
      setAttachError(limitMessage(e) ?? (e instanceof Error ? e.message : "Failed to attach photo"));
    }
  }

  const attachedIds = new Set([...entry.photos.map((p) => p.id), ...attachedNow]);
  const available = (library ?? []).filter((p) => !attachedIds.has(p.id));

  return (
    <div className="add-photos" style={{ margin: "0.75rem 0" }}>
      <button
        type="button"
        className="btn btn-secondary"
        onClick={() => {
          setLibraryError(null);
          setOpen((o) => !o);
        }}
        aria-expanded={open}
        disabled={full}
        aria-describedby={full ? "photo-limit-note" : undefined}
      >
        Add photos
      </button>
      {full && <LimitNote id="photo-limit-note">{PHOTO_LIMIT_NOTE}</LimitNote>}
      {open && !full && (
        <div style={{ marginTop: "0.75rem", display: "grid", gap: "1rem" }}>
          <div role="group" aria-label="From this phone">
            <h3>From this phone</h3>
            {/* Google Photos first (row 91, Andrew 2026-12-06): above "Choose files", not below the whole library. */}
            {googlePhotos && (
              <div
                role="group"
                aria-label="From Google Photos"
                style={{ display: "flex", justifyContent: "flex-end", marginBottom: "0.5rem" }}
              >
                {googlePhotos}
              </div>
            )}
            <input type="file" accept="image/*" multiple={room !== 1} onChange={handleFiles} aria-label="Choose photos" />
            {items.length > 0 && (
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
                        <button
                          type="button"
                          onClick={() => {
                            // Hide the button at once, so a second tap can't queue it again.
                            patch(it.id, { status: "queued", error: undefined });
                            enqueue([it.id]);
                          }}
                        >
                          Try again
                        </button>
                        )}
                      </>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div role="group" aria-label="From your library">
            <h3>From your library</h3>
            {libraryError && <p role="alert">{libraryError}</p>}
            {attachError && <p role="alert">{attachError}</p>}
            {library !== null && available.length === 0 && <p>No other photos in your library.</p>}
            <ul className="photo-grid">
              {available.map((p) => (
                <li key={p.id}>
                  <button
                    type="button"
                    aria-label="Add this photo to the entry"
                    onClick={() => void attachFromLibrary(p.id)}
                    style={{ padding: 0, border: 0, background: "none", cursor: "pointer" }}
                  >
                    <PhotoThumbnail photoId={p.id} alt="" className="thumbnail" />
                  </button>
                </li>
              ))}
            </ul>
          </div>

        </div>
      )}
    </div>
  );
}
