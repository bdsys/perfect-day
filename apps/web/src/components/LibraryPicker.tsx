"use client";
import { useMemo, useRef, useState } from "react";
import { api, ApiError, type Entry, type Photo } from "../lib/api";
import { formatDate } from "../lib/date";
import { daysAtFirst, isEntryDay, photoDays, showMore } from "../lib/photoDays";
import { PHOTO_LIMIT_NOTE, limitMessage } from "../lib/plan";
import LimitNote from "./LimitNote";
import { PhotoThumbnail } from "./PhotoThumbnail";

interface Props {
  entry: Entry;
  photos: Photo[];
  /** How many more photos the entry may take; null means no limit. */
  room: number | null;
  onChanged: (entry: Entry) => void;
  /** Adding didn't all go well, and the picker says how. */
  onProblem?: () => void;
}

/** How long one photo may take. Sending it again is safe, so a request that hangs is given up. */
const LIMIT_MS = 20_000;

function inTime<T>(work: Promise<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new DOMException("It took too long.", "TimeoutError")), LIMIT_MS);
    work.then(resolve, reject).finally(() => clearTimeout(timer));
  });
}

const count = (n: number) => `${n} photo${n === 1 ? "" : "s"}`;

/** Library photos for an entry (row 146): by day, ticked first, then added in one go. */
export function LibraryPicker({ entry, photos, room, onChanged, onProblem }: Props) {
  const [ticks, setTicks] = useState<ReadonlySet<string>>(new Set());
  // Added just now, or deleted elsewhere: not on offer, whatever the entry says so far.
  const [gone, setGone] = useState<ReadonlySet<string>>(new Set());
  const [moreDays, setMoreDays] = useState(0);
  const [adding, setAdding] = useState(false);
  const addingRef = useRef(false);
  const [problem, setProblem] = useState<string | null>(null);

  const { entry_date: start, entry_end_date: end } = entry;
  const attached = entry.photos;
  // Kept between taps: with thousands of photos, sorting again would make each tick lag.
  const days = useMemo(() => {
    const onEntry = new Set(attached.map((p) => p.id));
    return photoDays(photos.filter((p) => !onEntry.has(p.id) && !gone.has(p.id)), start, end);
  }, [photos, attached, gone, start, end]);
  const shown = daysAtFirst(days, start, end) + moreDays;
  // In the order on screen, and never more than the entry can take.
  const chosen = days.flatMap((d) => d.photos).map((p) => p.id).filter((id) => ticks.has(id)).slice(0, room ?? undefined);
  const isChosen = new Set(chosen);
  // A day with ticks stays in view, also when a nearer day comes back before it.
  const inView = days.filter((d, i) => i < shown || d.photos.some((p) => isChosen.has(p.id)));
  const roomLeft = room === null ? Infinity : room - chosen.length;

  function toggle(id: string) {
    setTicks(isChosen.has(id) ? new Set(chosen.filter((c) => c !== id)) : new Set([...chosen, id]));
  }

  async function add() {
    if (addingRef.current) return;
    addingRef.current = true;
    setAdding(true);
    setProblem(null);
    const added: string[] = [];
    const missing: string[] = [];
    let failure: unknown = null;
    for (const id of chosen) {
      try {
        await inTime(api.photos.attachToEntry(entry.id, id));
        added.push(id);
      } catch (e) {
        if (e instanceof ApiError && e.code === "photo_not_found") {
          missing.push(id);
          continue;
        }
        failure = e;
        break;
      }
    }
    const said: string[] = [];
    if (missing.length > 0) said.push(`${count(missing.length)} ${missing.length === 1 ? "is" : "are"} no longer in your library.`);
    if (failure) {
      said.push(
        limitMessage(failure) ??
          (added.length > 0
            ? `Added ${added.length} of ${chosen.length}. The rest are still ticked: try again.`
            : "Couldn’t add them. They’re still ticked: try again."),
      );
    }
    if (added.length > 0) {
      try {
        onChanged(await inTime(api.entries.get(entry.id)));
      } catch {
        said.push("Added. Reload the page to see them on the entry.");
      }
    }
    const done = [...added, ...missing];
    setGone((before) => new Set([...before, ...done]));
    setTicks((before) => new Set([...before].filter((id) => !done.includes(id))));
    if (said.length > 0) {
      setProblem(said.join(" "));
      onProblem?.();
    }
    setAdding(false);
    addingRef.current = false;
  }

  const several = end !== null && end !== start;
  return (
    <>
      {days.length === 0 ? (
        <p>No other photos in your library.</p>
      ) : (
        !isEntryDay(days[0].day, start, end) && (
          <p className="photo-day-note">
            No other photos from {several ? "these days" : "this day"}.{days[0].day !== null && " These are the closest."}
          </p>
        )
      )}
      {inView.map(({ day, photos: ofDay }) => {
        const name = day === null ? "No date" : formatDate(day);
        const some = ofDay.some((p) => isChosen.has(p.id));
        const open = ofDay.filter((p) => !isChosen.has(p.id));
        const clears = some && (open.length === 0 || roomLeft === 0);
        const word = clears ? "Clear" : "Select all";
        return (
          <div key={day ?? "none"} role="group" aria-label={name} className="photo-day">
            <div className="photo-day-head">
              <h4>{name}</h4>
              <button
                type="button"
                className="talk-link"
                aria-label={`${word}: ${name}`}
                disabled={adding || (!clears && roomLeft === 0)}
                onClick={() => {
                  const ids = new Set(ofDay.map((p) => p.id));
                  setTicks(
                    clears
                      ? new Set(chosen.filter((id) => !ids.has(id)))
                      : new Set([...chosen, ...open.slice(0, roomLeft).map((p) => p.id)]),
                  );
                }}
              >
                {word}
              </button>
            </div>
            <ul className="photo-grid">
              {ofDay.map((p, i) => (
                <li key={p.id}>
                  <button
                    type="button"
                    className="photo-tick"
                    aria-pressed={isChosen.has(p.id)}
                    aria-label={`Photo ${i + 1} of ${ofDay.length}, ${name}`}
                    disabled={adding || (roomLeft === 0 && !isChosen.has(p.id))}
                    onClick={() => toggle(p.id)}
                  >
                    <PhotoThumbnail photoId={p.id} alt="" className="thumbnail" />
                  </button>
                </li>
              ))}
            </ul>
          </div>
        );
      })}
      {inView.length < days.length && (
        <button
          type="button"
          className="btn btn-secondary photo-more"
          onClick={() => setMoreDays(moreDays + showMore(days, shown) - shown)}
        >
          Show more
        </button>
      )}
      {(problem || chosen.length > 0) && (
        <div className="photo-add-bar">
          {problem && <p role="alert">{problem}</p>}
          {roomLeft === 0 && !problem && <LimitNote>{PHOTO_LIMIT_NOTE}</LimitNote>}
          {chosen.length > 0 && (
            <button type="button" className="btn btn-primary" disabled={adding} onClick={() => void add()}>
              {adding ? "Adding…" : `Add ${count(chosen.length)}`}
            </button>
          )}
        </div>
      )}
    </>
  );
}
