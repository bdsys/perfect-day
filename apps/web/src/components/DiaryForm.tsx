'use client'

import { useRef, useState, type ReactNode } from 'react'
import { PlaceSearch } from './PlaceSearch'
import { BIRTH_DATE_MESSAGES, birthDateRange } from '@/lib/birthDate'
import { nameRuleWord } from '@/lib/nameRule'

export interface DiaryFormValues {
  name: string
  subject_relation: string | null
  subject_name: string | null
  /** Only for "My child"; null for anyone else, which removes a stored one. */
  birth_date: string | null
  tone_hint: string
  voice_override: string | null
  scan_interval_minutes: number
  timezone: string
  /** Home place (edit mode). Sent only when the parent changes it; null clears it. */
  location_name?: string | null
  lat?: number | null
  lon?: number | null
  /** Create only, while the switch shows: false makes the name rule turned off. */
  name_rule_enabled?: boolean
}

interface DiaryFormProps {
  mode: 'create' | 'edit'
  initialValues?: Partial<DiaryFormValues>
  saving: boolean
  /** Show what the diary's name rule looks for (the parent knows whether it exists). */
  showNameRule: boolean
  /** Goes under the birth date, while there is one. */
  underBirthDate?: ReactNode
  onSave: (values: DiaryFormValues) => void
}

const RELATION_OPTIONS = [
  { label: 'Myself', value: 'self' },
  { label: 'My child', value: 'child' },
  { label: 'My family', value: 'family' },
  { label: 'Someone else', value: 'other_person' },
]

const SCAN_OPTIONS = [
  { label: 'Every 30 minutes', value: 30 },
  { label: 'Every 60 minutes', value: 60 },
  { label: 'Every 2 hours', value: 120 },
  { label: 'Every 6 hours', value: 360 },
]

function defaultTimezone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone
  } catch {
    return 'UTC'
  }
}

export function DiaryForm({ mode, initialValues, saving, showNameRule, underBirthDate, onSave }: DiaryFormProps) {
  const [name, setName] = useState(initialValues?.name ?? '')
  const [subjectRelation, setSubjectRelation] = useState<string | null>(
    initialValues?.subject_relation ?? null
  )
  const [subjectName, setSubjectName] = useState(initialValues?.subject_name ?? '')
  const [birthDate, setBirthDate] = useState(initialValues?.birth_date ?? '')
  const [birthDateError, setBirthDateError] = useState('')
  const birthDateInput = useRef<HTMLInputElement>(null)
  const birthDates = birthDateRange()
  const [toneHint, setToneHint] = useState(initialValues?.tone_hint ?? 'warm, narrative')
  const [voiceOverride, setVoiceOverride] = useState<string>(
    initialValues?.voice_override ?? ''
  )
  const [scanInterval, setScanInterval] = useState(
    initialValues?.scan_interval_minutes ?? 60
  )
  const [timezone, setTimezone] = useState(
    initialValues?.timezone ?? defaultTimezone()
  )
  const [nameRuleOn, setNameRuleOn] = useState(true)
  const [showAdvanced, setShowAdvanced] = useState(false)
  // undefined = unchanged; null = removed
  const [home, setHome] = useState<{ location_name: string; lat: number; lon: number } | null | undefined>(
    undefined,
  )
  const homeName = home === undefined ? (initialValues?.location_name ?? null) : home?.location_name ?? null

  // No relation button chosen counts as `self`, which is what the form sends.
  const ruleWord = showNameRule ? nameRuleWord(subjectName, subjectRelation ?? 'self') : null

  function handleSave() {
    if (!name.trim()) return
    if (subjectRelation === 'child') {
      // A half-typed date reads as empty, so without this it would be dropped, or remove the stored one.
      const problem = birthDateInput.current?.validity.badInput
        ? BIRTH_DATE_MESSAGES.incomplete
        : birthDate > birthDates.max
        ? BIRTH_DATE_MESSAGES.birth_date_in_future
        : birthDate && birthDate < birthDates.min
        ? BIRTH_DATE_MESSAGES.birth_date_too_old
        : ''
      setBirthDateError(problem)
      if (problem) {
        birthDateInput.current?.focus()
        return
      }
    }
    onSave({
      name: name.trim(),
      // Backend stores subject_relation as a non-nullable string (default
      // "self") — fall back to that when no relation button was selected.
      subject_relation: subjectRelation ?? 'self',
      subject_name: subjectName.trim() || null,
      birth_date: subjectRelation === 'child' ? birthDate || null : null,
      tone_hint: toneHint,
      voice_override: voiceOverride || null,
      scan_interval_minutes: scanInterval,
      timezone,
      ...(mode === 'create' && ruleWord ? { name_rule_enabled: nameRuleOn } : {}),
      ...(home === undefined
        ? {}
        : home === null
        ? { location_name: null, lat: null, lon: null }
        : home),
    })
  }

  const submitLabel = saving
    ? 'Saving…'
    : mode === 'edit'
    ? 'Save changes'
    : 'Create diary'

  return (
    <div>
      {/* Name */}
      <div className="form-field">
        <label className="form-label" htmlFor="diary-name">Name</label>
        <input
          id="diary-name"
          type="text"
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="My diary"
        />
      </div>

      {/* Relationship */}
      <div className="form-field">
        <div className="form-label">Who is this diary about?</div>
        <div style={{ display: 'flex', gap: '0.4rem', flexWrap: 'wrap', marginTop: '0.25rem' }}>
          {RELATION_OPTIONS.map(({ label, value }) => (
            <button
              key={value}
              type="button"
              className={`btn ${subjectRelation === value ? 'btn-primary' : 'btn-secondary'}`}
              onClick={() => setSubjectRelation(value)}
            >
              {label}
            </button>
          ))}
        </div>
        <p style={{ fontSize: '0.8rem', color: 'var(--text-muted)', marginTop: '0.3rem' }}>
          Sets the narrative voice — &ldquo;My child&rdquo; writes the diary <em>to</em> them (&ldquo;you&rdquo;).
        </p>
      </div>

      {/* Their name */}
      <div className="form-field">
        <label className="form-label" htmlFor="diary-subject-name">
          Their name <span style={{ fontWeight: 400, color: 'var(--text-muted)' }}>(optional)</span>
        </label>
        <input
          id="diary-subject-name"
          type="text"
          value={subjectName}
          onChange={(e) => setSubjectName(e.target.value)}
          placeholder="e.g. Emma"
          aria-describedby={ruleWord ? 'diary-name-rule' : undefined}
        />
        {ruleWord && mode === 'create' && (
          <label className="switch-row">
            <span>Start drafts from my calendar</span>
            <input
              type="checkbox"
              role="switch"
              className="switch"
              checked={nameRuleOn}
              onChange={(e) => setNameRuleOn(e.target.checked)}
              aria-describedby="diary-name-rule"
            />
          </label>
        )}
        {ruleWord && (
          <p id="diary-name-rule" style={{ fontSize: '0.8rem', color: 'var(--text-muted)', marginTop: '0.3rem', overflowWrap: 'anywhere' }}>
            {(mode === 'create' && !nameRuleOn
              ? `We won't start drafts when a calendar event mentions "${ruleWord}".`
              : `When a calendar event mentions "${ruleWord}", we'll start a draft for you.`) +
              ' You can change this on the rules page.'}
          </p>
        )}
      </div>

      {subjectRelation === 'child' && (
        <div className="form-field">
          <label className="form-label" htmlFor="diary-birth-date">
            Their birth date <span style={{ fontWeight: 400, color: 'var(--text-muted)' }}>(optional)</span>
          </label>
          <input
            id="diary-birth-date"
            ref={birthDateInput}
            type="date"
            value={birthDate}
            min={birthDates.min}
            max={birthDates.max}
            onChange={(e) => {
              setBirthDate(e.target.value)
              setBirthDateError('')
            }}
            aria-invalid={birthDateError ? true : undefined}
            aria-describedby={birthDateError ? 'diary-birth-date-error diary-birth-date-hint' : 'diary-birth-date-hint'}
          />
          {birthDateError && (
            <p id="diary-birth-date-error" role="alert" className="error-message" style={{ marginTop: '0.3rem' }}>{birthDateError}</p>
          )}
          <p id="diary-birth-date-hint" style={{ fontSize: '0.8rem', color: 'var(--text-muted)', marginTop: '0.3rem' }}>
            Shows how old they were on each entry, to everyone who can see it. The AI never gets it.
          </p>
          {birthDate && underBirthDate}
        </div>
      )}

      {/* Tone */}
      <div className="form-field">
        <label className="form-label" htmlFor="diary-tone">Tone</label>
        <input
          id="diary-tone"
          type="text"
          value={toneHint}
          onChange={(e) => setToneHint(e.target.value)}
          placeholder="warm, narrative"
        />
      </div>

      {mode === 'edit' && (
        <div className="form-field">
          <span className="form-label">Home location</span>
          <p style={{ fontSize: '0.85rem', color: 'var(--text-muted)', margin: '0 0 0.25rem' }}>
            {homeName ?? 'Not set'} — used for weather when an entry has no place of its own.
          </p>
          <PlaceSearch
            label="Home location"
            onSelect={(place) =>
              setHome({
                location_name: [place.name, place.country === 'United States' ? place.admin1 : place.country]
                  .filter(Boolean)
                  .join(', '),
                lat: place.lat,
                lon: place.lon,
              })
            }
          />
          {homeName && (
            <button type="button" className="btn btn-secondary" style={{ marginTop: '0.25rem' }} onClick={() => setHome(null)}>
              Remove home location
            </button>
          )}
        </div>
      )}

      {/* Advanced disclosure */}
      <div style={{ marginTop: '0.5rem' }}>
        <button
          type="button"
          className="btn btn-secondary"
          style={{ fontSize: '0.85rem' }}
          onClick={() => setShowAdvanced((v) => !v)}
        >
          {showAdvanced ? '▴ Advanced' : '▾ Advanced'}
        </button>

        {showAdvanced && (
          <div style={{ marginTop: '0.75rem', display: 'flex', flexDirection: 'column', gap: '0.75rem' }}>
            {/* Voice override */}
            <div className="form-field">
              <label className="form-label" htmlFor="diary-voice">Narrative voice</label>
              <select
                id="diary-voice"
                value={voiceOverride}
                onChange={(e) => setVoiceOverride(e.target.value)}
              >
                <option value="">Auto (from relationship)</option>
                <option value="first_singular">I / me</option>
                <option value="first_plural">we / us</option>
                <option value="second">you</option>
                <option value="third">their name / they</option>
              </select>
            </div>

            {/* Scan frequency */}
            <div className="form-field">
              <label className="form-label" htmlFor="diary-scan-interval">Scan frequency</label>
              <select
                id="diary-scan-interval"
                value={scanInterval}
                onChange={(e) => setScanInterval(Number(e.target.value))}
              >
                {SCAN_OPTIONS.map(({ label, value }) => (
                  <option key={value} value={value}>{label}</option>
                ))}
              </select>
            </div>

            {/* Timezone */}
            <div className="form-field">
              <label className="form-label" htmlFor="diary-timezone">Timezone</label>
              <input
                id="diary-timezone"
                type="text"
                value={timezone}
                onChange={(e) => setTimezone(e.target.value)}
                placeholder="America/Los_Angeles"
              />
            </div>
          </div>
        )}
      </div>

      <div style={{ marginTop: '1.25rem' }}>
        <button
          type="button"
          className="btn btn-primary"
          onClick={handleSave}
          disabled={saving || !name.trim()}
        >
          {submitLabel}
        </button>
      </div>
    </div>
  )
}
