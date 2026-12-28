"use client";
import { Suspense, useEffect, useRef, useState } from "react";
import AppHeader from "@/components/AppHeader";
import { api, Photo, type PhotoStorage } from "@/lib/api";
import LimitNote from "@/components/LimitNote";
import { STORAGE_FULL_NOTE, STORAGE_NEAR_FULL_NOTE, storageUse } from "@/lib/plan";
import { PhotoThumbnail } from "@/components/PhotoThumbnail";
import { UploadQueueList } from "@/components/UploadQueueList";
import { usePhotoUploadQueue } from "@/lib/usePhotoUploadQueue";
import { PhotoLightbox } from "@/components/PhotoLightbox";
import { useRouter, useSearchParams } from "next/navigation";
import { useAuth } from "@/lib/auth-context";
import { GooglePhotosPick } from "@/components/GooglePhotosPick";
import { PhotoImportNotice } from "@/components/PhotoImportNotice";
import { dateInZone } from "@/lib/date";
import { googleStatusMessage } from "@/lib/googleStatus";

/** Google sends the browser back here after "Connect Google Photos" (row 110): say how it went. */
function GoogleStatusBanner() {
  const searchParams = useSearchParams();
  const msg = googleStatusMessage({
    status: searchParams.get("google"),
    missing: searchParams.get("missing"),
    reason: searchParams.get("reason"),
    expected: searchParams.get("expected"),
    page: "photos",
  });
  if (!msg) return null;
  return (
    <p className={msg.isError ? "error-message" : "success-message"} style={{ marginBottom: "1rem" }}>
      {msg.text}
    </p>
  );
}

export default function UserPhotosPage() {
  const [photos, setPhotos] = useState<Photo[]>([]);
  const [openIndex, setOpenIndex] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  // Google Photos into the library (row 110), wired as on an entry.
  const [noticeKey, setNoticeKey] = useState(0);
  const [pickerOpening, setPickerOpening] = useState(false);
  const [importInFlight, setImportInFlight] = useState(false);
  const [importCopying, setImportCopying] = useState(false);

  const { user, loading: authLoading } = useAuth();
  const router = useRouter();
  // Row 108: signed out, go to sign-in (and back here after), as /diaries and /photo-inbox do.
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

  // How much storage the photos use: again whenever the list of photos changes.
  const [storage, setStorage] = useState<PhotoStorage | null>(null);
  useEffect(() => {
    if (!signedIn) return;
    let cancelled = false;
    api.auth
      .myPlan()
      .then((plan) => {
        if (!cancelled) setStorage(plan.storage);
      })
      .catch(() => {
        /* only a line of text: the photos themselves are what matters here */
      });
    return () => {
      cancelled = true;
    };
  }, [signedIn, photos]);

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

  async function reloadLibrary() {
    try {
      setPhotos(await api.photos.listForUser());
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to refresh photos");
    }
  }

  function handleFiles(e: React.ChangeEvent<HTMLInputElement>) {
    const input = e.target;
    const files = Array.from(input.files ?? []);
    input.value = "";
    addFiles(files);
  }

  if (!user) return null;

  const openTaken = openIndex === null ? null : photos[openIndex]?.taken_at;

  return (
    <>
      <AppHeader back={{ href: '/diaries', label: '← Diaries' }} />
      <main className="container" style={{ paddingTop: "1.5rem" }}>
        <h1>Photo library</h1>
        <Suspense>
          <GoogleStatusBanner />
        </Suspense>
        {error && <p role="alert">{error}</p>}
        {/* Google Photos right next to Upload photos (Andrew, 2026-12-15, row 110). */}
        <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", alignItems: "flex-start" }}>
          <button type="button" className="btn btn-primary" onClick={() => inputRef.current?.click()}>
            Upload photos
          </button>
          <GooglePhotosPick
            inFlight={importInFlight}
            copying={importCopying}
            onStarted={() => setNoticeKey((k) => k + 1)}
            onOpeningChange={setPickerOpening}
          />
        </div>
        <input
          ref={inputRef}
          type="file"
          accept="image/*"
          multiple
          onChange={handleFiles}
          aria-label="Choose photos"
          style={{ display: "none" }}
        />
        {storage && (
          <LimitNote>
            {storageUse(storage)}
            {storage.near_full && ` ${storage.full ? STORAGE_FULL_NOTE : STORAGE_NEAR_FULL_NOTE}`}
          </LimitNote>
        )}
        <PhotoImportNotice
          refreshKey={noticeKey}
          watching={pickerOpening}
          onFinished={() => void reloadLibrary()}
          onInFlightChange={(inFlight, copying) => {
            setImportInFlight(inFlight);
            setImportCopying(copying);
          }}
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
                  if (!window.confirm("Delete this photo? It goes from your library and from every entry it’s on, and you can’t undo this. We erase it for good after 30 days.")) return;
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
            // Named after the day it was here, not in UTC.
            day={openTaken && dateInZone(openTaken)}
          />
        )}
      </main>
    </>
  );
}
