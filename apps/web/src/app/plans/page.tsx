'use client'

import { useEffect, useState } from 'react'
import AppHeader from '@/components/AppHeader'
import { useAuth } from '@/lib/auth-context'
import { api, type PublicPlan } from '@/lib/api'
import { formatGB } from '@/lib/plan'
import { PLANS, PLAN_ROWS, PLANS_NOTE, STORAGE_ROW_LABEL } from '@/lib/plans'

export default function PlansPage() {
  // The public home page links here too, and a visitor has nothing to go back to. Home, not
  // Diaries: family may only have a Feed.
  const { user } = useAuth()
  const [plans, setPlans] = useState<PublicPlan[]>([])
  useEffect(() => {
    let cancelled = false
    api.plans
      .list()
      .then(p => {
        if (!cancelled) setPlans(p)
      })
      .catch(() => {
        /* the row says "…"; the rest of the table stands */
      })
    return () => {
      cancelled = true
    }
  }, [])
  const storage = PLANS.map(name => {
    const plan = plans.find(p => p.plan_name === name)
    return plan ? formatGB(plan.storage_bytes) : '…'
  })
  return (
    <>
      <AppHeader back={user ? { href: '/', label: '← Home' } : undefined} />

      <div className="page-container">
        <div className="page-header">
          <h1 className="page-title">Plans</h1>
        </div>

        <table className="plans-table">
          <thead>
            <tr>
              <td />
              {PLANS.map(p => (
                <th key={p} scope="col">{p}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {[...PLAN_ROWS, { label: STORAGE_ROW_LABEL, values: storage }].map(r => (
              <tr key={r.label}>
                <th scope="row">{r.label}</th>
                {r.values.map((v, i) => (
                  <td key={PLANS[i]}>{v}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>

        <p className="limit-note">{PLANS_NOTE}</p>
      </div>
    </>
  )
}
