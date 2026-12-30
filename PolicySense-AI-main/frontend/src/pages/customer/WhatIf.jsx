import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { AlertTriangle, Calculator, CalendarClock, Check, Info, ShieldAlert, Sparkles } from 'lucide-react'
import { api } from '../../services'
import { useAsync } from '../../hooks/useAsync'
import { Badge, CardSkeleton, EmptyState, ErrorState, PageHeader } from '../../components/ui'
import { cx, fmtDate, fmtDateLong } from '../../utils'

const money2 = (n) => (n == null ? '—' : `₹${Number(n).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`)
const SCENARIOS = [['late', 'Pay late'], ['missed', 'Miss the payment'], ['switch', 'Change my plan']]
const QUICK_DAYS = [0, 5, 10, 20, 35, 100]
const SWITCH_PLANS = ['Half-yearly', 'Quarterly', 'Monthly', 'Yearly']

const TONE = {
  on_time: { box: 'border-emerald-200 bg-emerald-50', icon: Check, color: 'text-emerald-600' },
  ok: { box: 'border-emerald-200 bg-emerald-50', icon: Check, color: 'text-emerald-600' },
  grace: { box: 'border-amber-200 bg-amber-50', icon: AlertTriangle, color: 'text-amber-600' },
  late: { box: 'border-amber-200 bg-amber-50', icon: AlertTriangle, color: 'text-amber-600' },
  lapsed: { box: 'border-red-200 bg-red-50', icon: ShieldAlert, color: 'text-red-600' },
  penalised: { box: 'border-red-200 bg-red-50', icon: ShieldAlert, color: 'text-red-600' },
  not_defined: { box: 'border-navy-100 bg-navy-50', icon: Info, color: 'text-azure-600' },
  not_permitted: { box: 'border-navy-100 bg-navy-50', icon: Info, color: 'text-azure-600' },
  inactive: { box: 'border-navy-100 bg-navy-50', icon: Info, color: 'text-azure-600' },
}

export default function WhatIf() {
  const navigate = useNavigate()
  const { data: policies, loading, error, reload } = useAsync(() => api.getPaymentPlans())
  const [policyId, setPolicyId] = useState(null)
  const [scenario, setScenario] = useState('late')
  const [days, setDays] = useState(10)
  const [plan, setPlan] = useState('Quarterly')
  const list = (policies || []).filter((p) => p.policy_status === 'Active')
  const active = list.find((p) => p.policy_id === policyId) || list[0]
  const sim = useAsync(
    () => (active ? api.getWhatIf({ policyId: active.policy_id, scenario, days, plan }) : Promise.resolve(null)),
    [active?.policy_id, scenario, days, plan],
  )
  if (error) return <ErrorState message={error} onRetry={reload} />
  const r = sim.data
  const tone = r ? TONE[r.status] || TONE.not_defined : null
  const Icon = tone?.icon
  const bandIndex = r && r.bands ? r.bands.findIndex((b) => days >= b.from_day && (b.to_day == null || days <= b.to_day)) : -1

  return (
    <div>
      <PageHeader title="What-if Simulator" subtitle="See exactly what happens if you pay late, miss a payment or change your plan, using the rules in your policy documents and your own numbers."
        actions={active && <button className="btn-outline" onClick={() => navigate('/app/assistant', { state: { prompt: scenario === 'missed' ? `What happens if I miss my ${active.policy_type} premium?` : scenario === 'switch' ? `What if I switch my ${active.policy_type} policy to ${plan}?` : `What happens if I pay my ${active.policy_type} premium ${days} days late?` } })}><Sparkles className="h-4 w-4" />Ask AI</button>} />

      {loading ? <CardSkeleton /> : !active ? (
        <div className="card"><EmptyState icon={Calculator} title="No active policy" text="The simulator works on active policies." /></div>
      ) : (
        <>
          {list.length > 1 && (
            <div className="mb-4 flex flex-wrap gap-2" role="tablist" aria-label="Choose a policy">
              {list.map((p) => (
                <button key={p.policy_id} role="tab" aria-selected={p.policy_id === active.policy_id} onClick={() => setPolicyId(p.policy_id)}
                  className={cx('rounded-xl border px-4 py-2 text-left text-sm transition', p.policy_id === active.policy_id ? 'border-azure-500 bg-azure-50 font-semibold text-navy-900' : 'border-navy-100 bg-white text-navy-600 hover:bg-navy-50')}>
                  {p.policy_name}<span className="ml-2 text-xs font-normal text-navy-400">{p.policy_number}</span>
                </button>
              ))}
            </div>
          )}

          <div className="card mb-5 p-5">
            <div className="mb-4 flex flex-wrap gap-2" role="tablist" aria-label="Scenario">
              {SCENARIOS.map(([k, label]) => (
                <button key={k} role="tab" aria-selected={scenario === k} onClick={() => setScenario(k)}
                  className={cx('rounded-full border px-4 py-1.5 text-sm font-medium transition', scenario === k ? 'border-azure-500 bg-azure-500 text-white' : 'border-navy-200 bg-white text-navy-600 hover:bg-navy-50')}>{label}</button>
              ))}
            </div>

            {scenario === 'late' && (
              <div>
                <label htmlFor="days" className="text-sm font-semibold">If I pay <span className="text-azure-600">{days} day{days === 1 ? '' : 's'}</span> after the due date</label>
                <input id="days" type="range" min="0" max="120" value={days} onChange={(e) => setDays(Number(e.target.value))} className="mt-3 w-full accent-azure-500" aria-label="Days late" />
                <div className="mt-2 flex flex-wrap gap-2">
                  {QUICK_DAYS.map((d) => (
                    <button key={d} onClick={() => setDays(d)} className={cx('rounded-full border px-3 py-1 text-xs font-medium', days === d ? 'border-azure-500 bg-azure-50 text-azure-700' : 'border-navy-200 text-navy-600 hover:bg-navy-50')}>{d === 0 ? 'On time' : `${d} days`}</button>
                  ))}
                </div>
              </div>
            )}
            {scenario === 'missed' && <p className="text-sm text-navy-600">What happens if the next premium is never paid.</p>}
            {scenario === 'switch' && (
              <div>
                <p className="mb-2 text-sm font-semibold">If I move to the</p>
                <div className="flex flex-wrap gap-2">
                  {SWITCH_PLANS.map((p) => (
                    <button key={p} onClick={() => setPlan(p)} className={cx('rounded-full border px-3 py-1.5 text-sm font-medium', plan === p ? 'border-azure-500 bg-azure-50 text-azure-700' : 'border-navy-200 text-navy-600 hover:bg-navy-50')}>{p}</button>
                  ))}
                </div>
              </div>
            )}
          </div>

          {sim.loading && !r ? <CardSkeleton /> : sim.error ? <ErrorState message={sim.error} onRetry={sim.reload} /> : r && (
            <div className="grid gap-5 lg:grid-cols-5">
              <div className="lg:col-span-3">
                <div className={cx('rounded-2xl border p-5', tone.box)} aria-live="polite">
                  <div className="flex items-start gap-3">
                    <Icon className={cx('mt-0.5 h-6 w-6 shrink-0', tone.color)} />
                    <div>
                      <p className="text-lg font-semibold text-navy-900">{r.headline}</p>
                      {r.scenario !== 'switch' && r.due_date && <p className="mt-1 text-sm text-navy-600">Next premium {money2(r.amount_due)} due on {fmtDateLong(r.due_date)}.</p>}
                    </div>
                  </div>
                  {r.scenario === 'late' && r.defined && r.late_fee != null && (
                    <dl className="mt-4 grid grid-cols-3 gap-3 text-center">
                      {[['Premium', r.amount_due], ['Late fee', r.late_fee], ['You pay', r.total_payable]].map(([k, v]) => (
                        <div key={k} className="rounded-xl bg-white/70 p-3"><dt className="text-xs text-navy-500">{k}</dt><dd className="mt-1 font-bold text-navy-900">{money2(v)}</dd></div>
                      ))}
                    </dl>
                  )}
                  {r.scenario === 'switch' && r.option && r.defined && (
                    <dl className="mt-4 grid grid-cols-3 gap-3 text-center">
                      {[['Each payment', r.option.instalment_amount], ['Total a year', r.option.total_per_year], ['Extra vs yearly', r.option.extra_vs_yearly]].map(([k, v]) => (
                        <div key={k} className="rounded-xl bg-white/70 p-3"><dt className="text-xs text-navy-500">{k}</dt><dd className="mt-1 font-bold text-navy-900">{money2(v)}</dd></div>
                      ))}
                    </dl>
                  )}
                </div>

                {r.consequences?.length > 0 && (
                  <ul className="card mt-4 space-y-3 p-5 text-sm text-navy-600">
                    {r.consequences.map((c, i) => <li key={i} className="flex gap-2"><Check className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />{c}</li>)}
                  </ul>
                )}
                {r.claims_payable === false && <p className="mt-3"><Badge tone="red">No claims payable in this period</Badge></p>}
                {r.sources?.length > 0 && (
                  <p className="mt-4 text-xs text-navy-500">Based on: {r.sources.map((s) => `${s.document} · Section ${s.section} ${s.title}`).join('; ')}</p>
                )}
                {r.scenario === 'switch' && r.defined && <button className="btn-primary mt-4" onClick={() => navigate('/app/payment-plan')}>Go to Payment Plan</button>}
              </div>

              <div className="space-y-5 lg:col-span-2">
                {r.timeline?.length > 0 && r.scenario !== 'switch' && (
                  <section>
                    <h2 className="mb-3 text-base font-semibold">Key dates</h2>
                    <ol className="card divide-y divide-navy-100">
                      {r.timeline.map((t, i) => (
                        <li key={i} className="flex gap-3 p-4 text-sm"><CalendarClock className="mt-0.5 h-4 w-4 shrink-0 text-azure-600" />
                          <div><p className="font-semibold">{t.label}: {fmtDate(t.date)}</p><p className="text-xs text-navy-500">{t.note}</p></div></li>
                      ))}
                    </ol>
                  </section>
                )}
                {r.scenario === 'late' && r.bands?.length > 0 && (
                  <section>
                    <h2 className="mb-3 text-base font-semibold">All cases at a glance</h2>
                    <div className="card divide-y divide-navy-100 text-sm">
                      {r.bands.map((b, i) => (
                        <div key={i} className={cx('p-4', i === bandIndex && 'bg-azure-50')}>
                          <p className="font-semibold">{b.label}</p><p className="text-xs text-navy-500">{b.outcome}</p>
                        </div>
                      ))}
                    </div>
                  </section>
                )}
              </div>
            </div>
          )}
          <p className="mt-6 text-xs text-navy-400">This simulator only uses rules written in your policy documents. Where a document is silent, it says so instead of guessing.</p>
        </>
      )}
    </div>
  )
}
