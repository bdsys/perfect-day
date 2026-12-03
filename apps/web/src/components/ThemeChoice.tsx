'use client'

import { useId } from 'react'
import { THEMES, type Theme } from '@/lib/theme'

const LABELS: Record<Theme, string> = { system: 'Match my device', light: 'Light', dark: 'Dark' }

interface Props {
  value: Theme
  onChange: (theme: Theme) => void
  /** id of the heading that names the group */
  labelledBy: string
}

export default function ThemeChoice({ value, onChange, labelledBy }: Props) {
  const group = useId()
  return (
    <div role="radiogroup" aria-labelledby={labelledBy} className="profile-row">
      {THEMES.map((t) => (
        <label key={t} style={{ display: 'flex', alignItems: 'center', gap: '0.35rem' }}>
          <input type="radio" name={group} checked={value === t} onChange={() => onChange(t)} />
          {LABELS[t]}
        </label>
      ))}
    </div>
  )
}
