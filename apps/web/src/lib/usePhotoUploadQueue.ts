"use client";
import { useCallback, useRef, useState } from "react";
import { api, ApiError } from "./api";
import { limitMessage } from "./plan";
import { useLatest } from "./useLatest";

/**
 * Several photos from one pick (tracker row 104): a row per photo with its own progress,
 * at most MAX_CONCURRENT uploading at once, and Try again on a failed one without
 * re-sending the others. An entry's "Add photos" and the Photos page share it; the entry
 * attaches each photo after it uploads (`afterUpload`), the Photos page does nothing more.
 */

export const MAX_CONCURRENT = 3;
export const MAX_BYTES = 52428800; // 50 MB, the API's limit
export const TOO_BIG = "This photo is over 50 MB.";

export function friendlyUploadError(e: unknown): string {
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

export type UploadItem = {
  id: number;
  file: File;
  status: "queued" | "uploading" | "done" | "error";
  progress: number;
  error?: string;
};

interface Options {
  /** The entry the photos are for: they need room on its diary owner's plan. */
  entryId?: string;
  /** Runs after a photo uploads, e.g. attaching it to an entry. A throw marks the row failed;
   * Try again then repeats only this step, not the upload. */
  afterUpload?: (photoId: string) => Promise<void>;
  /** Runs once when the queue empties after at least one photo finished. */
  onSettled: () => void | Promise<void>;
}

export function usePhotoUploadQueue({ entryId, afterUpload, onSettled }: Options) {
  const [items, setItems] = useState<UploadItem[]>([]);
  const nextId = useRef(1);
  const afterUploadRef = useLatest(afterUpload);
  const onSettledRef = useLatest(onSettled);
  const entryIdRef = useLatest(entryId);
  const filesRef = useRef(new Map<number, File>());
  // Uploaded photo per row: Try again after a failed afterUpload repeats it instead of re-uploading.
  const photoIdsRef = useRef(new Map<number, string>());

  const patch = useCallback((id: number, change: Partial<UploadItem>) => {
    setItems((prev) => prev.map((it) => (it.id === id ? { ...it, ...change } : it)));
  }, []);

  // One queue and one pool per queue, so at most MAX_CONCURRENT uploads run at once
  // no matter how many picks or retries happen.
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
            const photo = await api.photos.upload(file, (p) => patch(id, { progress: p }), entryIdRef.current);
            photoId = photo.id;
            photoIdsRef.current.set(id, photoId);
          }
          await afterUploadRef.current?.(photoId);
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
              await onSettledRef.current();
            } catch {
              /* the photos are stored; the list refreshes on next load */
            }
          }
        }
      })();
    }
  }, [patch, afterUploadRef, onSettledRef, entryIdRef]);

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

  /** Queue the picked files; one over 50 MB fails on its own row and is never sent. */
  const addFiles = useCallback(
    (files: File[]) => {
      if (files.length === 0) return;
      const toUpload: number[] = [];
      const added: UploadItem[] = files.map((file) => {
        const id = nextId.current++;
        if (file.size > MAX_BYTES) return { id, file, status: "error", progress: 0, error: TOO_BIG };
        filesRef.current.set(id, file);
        toUpload.push(id);
        return { id, file, status: "queued", progress: 0 };
      });
      setItems((prev) => [...prev, ...added]);
      enqueue(toUpload);
    },
    [enqueue],
  );

  const retry = useCallback(
    (id: number) => {
      // Hide the button at once, so a second tap can't queue it again.
      patch(id, { status: "queued", error: undefined });
      enqueue([id]);
    },
    [patch, enqueue],
  );

  return { items, addFiles, retry };
}
