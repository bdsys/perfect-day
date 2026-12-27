/** The plans table, shared by /plans and its markdown copy for agents (`lib/agentMarkdown.ts`). */
export const PLANS = ['Free', 'Plus', 'Family']

export const PLAN_ROWS: { label: string; values: string[] }[] = [
  { label: 'Diaries', values: ['1', '2', '4'] },
  { label: 'AI drafts per month', values: ['5', 'Unlimited', 'Unlimited'] },
  { label: 'Photos per entry', values: ['1', 'Unlimited', 'Unlimited'] },
  { label: 'People who can read', values: ['3', '10 per diary', 'Unlimited'] },
  { label: 'Editors', values: ['—', '—', '✓'] },
  { label: 'See when each person last looked', values: ['—', '✓', '✓'] },
  { label: 'Manual entries', values: ['Unlimited', 'Unlimited', 'Unlimited'] },
  { label: 'Backfill', values: ['—', '✓', '✓'] },
]

/** Its numbers come from the API (GET /v1/plans), so that they can't differ from the limits. */
export const STORAGE_ROW_LABEL = 'Photo storage'

export const PLANS_NOTE = 'Paid plans are coming soon.'
