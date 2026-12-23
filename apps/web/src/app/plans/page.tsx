'use client'

import AppHeader from '@/components/AppHeader'
import { useAuth } from '@/lib/auth-context'
import { PLANS, PLAN_ROWS, PLANS_NOTE } from '@/lib/plans'

export default function PlansPage() {
  // The public home page links here too, and a visitor has no diaries to go back to.
  const { user } = useAuth()
  return (
    <>
      <AppHeader back={user ? { href: '/diaries', label: '← Diaries' } : undefined} />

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
            {PLAN_ROWS.map(r => (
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
