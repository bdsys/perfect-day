"use client";
import { Suspense, useEffect, useRef, useState } from "react";
import AppHeader from "@/components/AppHeader";
import { api, type LibraryPhoto, type PhotoStorage } from "@/lib/api";
import LimitNote from "@/components/LimitNote";
import { STORAGE_FULL_NOTE, STORAGE_NEAR_FULL_NOTE, storageUse } from "@/lib/plan";
import { PhotoLibrary } from "@/components/PhotoLibrary";
import { UploadQueueList } from "@/components/UploadQueueList";
import { usePhotoUploadQueue } from "@/lib/usePhotoUploadQueue";
import { useRouter, useSearchParams } from "next/navigation";
import { useAuth } from "@/lib/auth-context";
import { GooglePhotosPick } from "@/components/GooglePhotosPick";
import { PhotoImportNotice } from "@/components/PhotoImportNotice";
import { googleStatusMessage } from "@/lib/googleStatus";
import { downloadProblem } from "@/lib/downloads";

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

function DownloadBanner() {
  const said = downloadProblem(useSearchParams().get("download"));
  return said && <p className="error-message" style={{ marginBottom: "1rem" }}>{said}</p>;
}

export default function UserPhotosPage() {
  const [photos, setPhotos] = useState<LibraryPhoto[] | null>(null); // null: not loaded yet
  const [error, setError] = useState<string | null>(null);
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

  async function reloadLibrary() {
    try {
      setPhotos(await api.photos.listForUser());
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to refresh photos");
    }
  }

  const inputRef = useRef<HTMLInputElement>(null);
  // Several photos from one pick (row 104), three at a time; the library reloads once when they're done.
  const { items, addFiles, retry } = usePhotoUploadQueue({
    onSettled: reloadLibrary,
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
        <Suspense>
          <GoogleStatusBanner />
          <DownloadBanner />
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
        {photos && <PhotoLibrary photos={photos} reload={reloadLibrary} />}
      </main>
    </>
  );
}
