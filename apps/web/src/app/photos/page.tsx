"use client";
import { useEffect, useRef, useState } from "react";
import AppHeader from "@/components/AppHeader";
import { api, Photo } from "@/lib/api";
import { PhotoThumbnail } from "@/components/PhotoThumbnail";
import { UploadQueueList } from "@/components/UploadQueueList";
import { usePhotoUploadQueue } from "@/lib/usePhotoUploadQueue";
import { PhotoLightbox } from "@/components/PhotoLightbox";
import { useRouter } from "next/navigation";
import { useAuth } from "@/lib/auth-context";

export default function UserPhotosPage() {
  const [photos, setPhotos] = useState<Photo[]>([]);
  const [openIndex, setOpenIndex] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);

  const { user, loading: authLoading } = useAuth();
  const router = useRouter();
  // Row 108: signed out, go to sign-in (and back here after), as /diaries and /shared do.
  useEffect(() => {
    if (!authLoading && !user) router.replace(`/login?next=${encodeURIComponent("/photos")}`);
  }, [user, authLoading, router]);

  const signedIn = !!user;
  useEffect(() => {
    if (!signedIn) return;
    let cancelled = false;
    api.photos
      .listForUser()
      .then((p) => {
        if (!cancelled) setPhotos(p);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : "Failed to load photos");
      });
    return () => {
      cancelled = true;
    };
  }, [signedIn]);

  const inputRef = useRef<HTMLInputElement>(null);
  // Several photos from one pick (row 104), three at a time; the library reloads once when they're done.
  const { items, addFiles, retry } = usePhotoUploadQueue({
    onSettled: async () => {
      try {
        setPhotos(await api.photos.listForUser());
      } catch (e) {
        setError(e instanceof Error ? e.message : "Failed to refresh photos");
      }
    },
  });

  function handleFiles(e: React.ChangeEvent<HTMLInputElement>) {
    const input = e.target;
    const files = Array.from(input.files ?? []);
    input.value = "";
    addFiles(files);
  }

  if (!user) return null;

  return (
    <>
      <AppHeader back={{ href: '/diaries', label: '← Diaries' }} />
      <main className="container" style={{ paddingTop: "1.5rem" }}>
        <h1>Photo library</h1>
        {error && <p role="alert">{error}</p>}
        <button type="button" className="btn btn-primary" onClick={() => inputRef.current?.click()}>
          Upload photos
        </button>
        <input
          ref={inputRef}
          type="file"
          accept="image/*"
          multiple
          onChange={handleFiles}
          aria-label="Choose photos"
          style={{ display: "none" }}
        />
        <UploadQueueList items={items} onRetry={retry} />
        <ul className="photo-grid">
          {photos.map((p, i) => (
            <li key={p.id} data-photo-id={p.id}>
              <PhotoThumbnail
                photoId={p.id}
                alt=""
                onClick={() => setOpenIndex(i)}
                className="thumbnail"
              />
              <button
                type="button"
                className="thumbnail-action"
                aria-label="Delete photo"
                disabled={deleting}
                onClick={async (e) => {
                  e.stopPropagation();
                  if (!window.confirm("Delete this photo? This cannot be undone.")) return;
                  setError(null);
                  setDeleting(true);
                  try {
                    await api.photos.delete(p.id);
                    setPhotos(prev => prev.filter(x => x.id !== p.id));
                    const refreshed = await api.photos.listForUser();
                    setPhotos(refreshed);
                    setOpenIndex(prev => prev !== null && prev >= refreshed.length ? null : prev);
                  } catch (err) {
                    setError(err instanceof Error ? err.message : "Failed to delete photo");
                  } finally {
                    setDeleting(false);
                  }
                }}
              >
                ×
              </button>
            </li>
          ))}
        </ul>
        {openIndex !== null && (
          <PhotoLightbox
            photoIds={photos.map((p) => p.id)}
            index={openIndex}
            onIndexChange={setOpenIndex}
            onClose={() => setOpenIndex(null)}
          />
        )}
      </main>
    </>
  );
}
