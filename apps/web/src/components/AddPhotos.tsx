"use client";
import { useEffect, useState } from "react";
import { api, type Entry, type Photo, type PhotoStorageRoom } from "../lib/api";
import { PhotoThumbnail } from "./PhotoThumbnail";
import LimitNote from "./LimitNote";
import { PHOTO_LIMIT_NOTE, STORAGE_FULL_NOTE, STORAGE_NEAR_FULL_NOTE, limitMessage } from "../lib/plan";
import { useLatest } from "../lib/useLatest";
import { usePhotoUploadQueue } from "../lib/usePhotoUploadQueue";
import { UploadQueueList } from "./UploadQueueList";

interface Props {
  entry: Entry;
  onChanged: (entry: Entry) => void;
  /** Slot for the "From Google Photos" option (the entry page passes <GooglePhotosPick />). */
  googlePhotos?: React.ReactNode;
  /** How many more photos the entry may take; null means no limit. */
  room?: number | null;
}

export function AddPhotos({ entry, onChanged, googlePhotos, room = null }: Props) {
  const full = room === 0;
  const [open, setOpen] = useState(false);
  const [library, setLibrary] = useState<Photo[] | null>(null);
  const [libraryError, setLibraryError] = useState<string | null>(null);
  const [attachedNow, setAttachedNow] = useState<Set<string>>(new Set());
  const [attachError, setAttachError] = useState<string | null>(null);
  const [storage, setStorage] = useState<PhotoStorageRoom | null>(null);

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

  const photoCount = entry.photos.length;
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    api.photos
      .storageForEntry(entry.id)
      .then((s) => {
        if (!cancelled) setStorage(s);
      })
      .catch(() => {
        /* only a note: the server still checks every photo */
      });
    return () => {
      cancelled = true;
    };
  }, [open, entry.id, photoCount]);

  const entryRef = useLatest(entry);
  const onChangedRef = useLatest(onChanged);
  // Each photo is attached right after it uploads, to the entry it was picked for; the entry
  // reloads once when the pick is done.
  const { items, addFiles, retry } = usePhotoUploadQueue({
    entryId: entry.id,
    afterUpload: async (photoId) =>
      (await api.photos.attachToEntry(entry.id, photoId)).already_on_entry ?? false,
    onSettled: async () => {
      onChangedRef.current(await api.entries.get(entryRef.current.id));
    },
  });

  function handleFiles(e: React.ChangeEvent<HTMLInputElement>) {
    const input = e.target;
    const files = Array.from(input.files ?? []);
    input.value = "";
    addFiles(files);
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
          {storage?.near_full && <LimitNote>{storage.full ? STORAGE_FULL_NOTE : STORAGE_NEAR_FULL_NOTE}</LimitNote>}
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
            <UploadQueueList items={items} onRetry={retry} />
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
