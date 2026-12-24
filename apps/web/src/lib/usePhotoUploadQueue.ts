"use client";
import { useEffect, useLayoutEffect, useState, useSyncExternalStore } from "react";
import { createPhotoUploadQueue, type UploadQueueOptions } from "./photoUploadQueue";

export { MAX_BYTES, MAX_CONCURRENT, TOO_BIG, friendlyUploadError, type UploadItem } from "./photoUploadQueue";

/**
 * The upload queue (photoUploadQueue.ts) for one screen: an entry's "Add photos", which
 * attaches each photo after it uploads (`afterUpload`), and the Photos page, which does
 * nothing more. Photos under way carry on when the screen is left for another in the app.
 */
export function usePhotoUploadQueue(options: UploadQueueOptions) {
  const [queue] = useState(createPhotoUploadQueue);
  const items = useSyncExternalStore(queue.subscribe, queue.getItems, queue.getItems);
  useLayoutEffect(() => queue.setOptions(options));
  useEffect(() => queue.mount(), [queue]);
  return { items, addFiles: queue.addFiles, retry: queue.retry };
}
