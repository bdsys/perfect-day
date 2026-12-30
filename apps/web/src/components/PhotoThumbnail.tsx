"use client";
import { useEffect, useRef, useState } from "react";
import { usePrinting } from "../lib/printing";
import { usePhotoBlob } from "../lib/usePhotoBlob";

interface PhotoThumbnailProps {
  photoId: string;
  alt: string;
  onClick?: () => void;
  className?: string;
  /** In Recently deleted: only its owner can still see it. */
  deleted?: boolean;
  /** false: not on paper, so printing neither loads it nor waits for it. */
  print?: boolean;
}

/**
 * A small picture, asked for only when it is near the screen: a library of 150 used to ask
 * for all of them at once. Until it arrives its box holds the place, so nothing moves.
 */
export function PhotoThumbnail({ photoId, alt, onClick, className, deleted, print = true }: PhotoThumbnailProps) {
  const box = useRef<HTMLDivElement>(null);
  const [near, setNear] = useState(false);
  const printing = usePrinting();
  const { src, error } = usePhotoBlob(photoId, deleted ? "deleted" : "thumb", near || (printing && print));
  const loading = !src && !error;

  useEffect(() => {
    if (!loading || !box.current) return;
    const observer = new IntersectionObserver(
      (seen) => setNear(seen[seen.length - 1].isIntersecting),
      // About one phone screen ahead, so scrolling normally never catches up with it.
      { rootMargin: "600px" },
    );
    observer.observe(box.current);
    return () => observer.disconnect();
  }, [loading, photoId]);

  if (error) return <div className={className} aria-label="failed to load" />;
  if (!src) return <div ref={box} className={className} aria-busy="true" data-picture={print || undefined} />;
  // eslint-disable-next-line @next/next/no-img-element -- blob: URL from encrypted storage, next/image cannot optimize
  return <img src={src} alt={alt} onClick={onClick} className={className} />;
}
