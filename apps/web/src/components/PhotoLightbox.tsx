"use client";
import { useEffect, useRef, type ReactNode } from "react";
import { usePhotoBlob } from "../lib/usePhotoBlob";
import { SavePhotoButton } from "./SavePhotoButton";

interface PhotoLightboxProps {
  photoIds: string[];
  index: number;
  onIndexChange: (i: number) => void;
  onClose: () => void;
  /** The day a saved copy is named after, YYYY-MM-DD. */
  day?: string | null;
  /** More about the photo, from the library only. */
  details?: ReactNode;
}

// A swipe: mostly sideways, and at least this far (px). Shorter or steeper touches are taps or scrolls.
const SWIPE_MIN_PX = 50;

const arrowStyle = (side: "left" | "right"): React.CSSProperties => ({
  position: "absolute",
  top: "50%",
  [side]: "0.5rem",
  transform: "translateY(-50%)",
  width: "3rem",
  height: "3rem",
  borderRadius: "50%",
  border: 0,
  background: "rgba(255,255,255,0.85)",
  color: "#111",
  fontSize: "1.75rem",
  lineHeight: 1,
  cursor: "pointer",
});

export function PhotoLightbox({ photoIds, index, onIndexChange, onClose, day, details }: PhotoLightboxProps) {
  const currentPhotoId = photoIds[index];
  const { src, error } = usePhotoBlob(currentPhotoId, "full");
  const hasPrev = index > 0;
  const hasNext = index < photoIds.length - 1;
  const touchStart = useRef<{ x: number; y: number } | null>(null);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") onClose();
      else if (e.key === "ArrowRight" && index < photoIds.length - 1) onIndexChange(index + 1);
      else if (e.key === "ArrowLeft" && index > 0) onIndexChange(index - 1);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [index, photoIds.length, onClose, onIndexChange]);

  function onTouchStart(e: React.TouchEvent) {
    const t = e.touches[0];
    touchStart.current = t ? { x: t.clientX, y: t.clientY } : null;
  }

  function onTouchEnd(e: React.TouchEvent) {
    const start = touchStart.current;
    touchStart.current = null;
    const t = e.changedTouches[0];
    if (!start || !t) return;
    const dx = t.clientX - start.x;
    const dy = t.clientY - start.y;
    if (Math.abs(dx) < SWIPE_MIN_PX || Math.abs(dx) <= Math.abs(dy)) return;
    if (dx < 0 && hasNext) onIndexChange(index + 1);
    else if (dx > 0 && hasPrev) onIndexChange(index - 1);
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Photo"
      onClick={onClose}
      onTouchStart={onTouchStart}
      onTouchEnd={onTouchEnd}
      style={{
        position: "fixed",
        inset: 0,
        background: "rgba(0,0,0,0.85)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        zIndex: 9999,
      }}
    >
      {error && <p role="alert" style={{ color: "white" }}>failed to load photo</p>}
      {src && (
        // eslint-disable-next-line @next/next/no-img-element -- blob: URL from encrypted storage
        <img
          src={src}
          alt=""
          onClick={(e) => e.stopPropagation()}
          style={{ maxHeight: "90vh", maxWidth: "90vw", objectFit: "contain" }}
        />
      )}
      {!error && <SavePhotoButton key={currentPhotoId} photoId={currentPhotoId} day={day} />}
      {details}
      {hasPrev && (
        <button
          type="button"
          aria-label="Previous photo"
          onClick={(e) => {
            e.stopPropagation();
            onIndexChange(index - 1);
          }}
          style={arrowStyle("left")}
        >
          ‹
        </button>
      )}
      {hasNext && (
        <button
          type="button"
          aria-label="Next photo"
          onClick={(e) => {
            e.stopPropagation();
            onIndexChange(index + 1);
          }}
          style={arrowStyle("right")}
        >
          ›
        </button>
      )}
      {photoIds.length > 1 && (
        <p
          aria-live="polite"
          style={{
            position: "absolute",
            bottom: "1rem",
            left: 0,
            right: 0,
            margin: 0,
            textAlign: "center",
            color: "white",
          }}
        >
          {`${index + 1} of ${photoIds.length}`}
        </p>
      )}
    </div>
  );
}
