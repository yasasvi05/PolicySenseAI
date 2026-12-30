import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { AlertTriangle, CalendarClock, Check, Info, Lock, PiggyBank, Sparkles } from 'lucide-react'
import { api } from '../../services'
import { useToast } from '../../context/ToastContext'
import { useAsync } from '../../hooks/useAsync'
import { Badge, CardSkeleton, ConfirmDialog, EmptyState, ErrorState, PageHeader } from '../../components/ui'
import { cx, fmtDate, fmtDateLong } from '../../utils'

const money2 = (n) => (n == null ? '—' : `₹${Number(n).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`)

const REC_STYLE = {
  save: { icon: PiggyBank, box: 'border-emerald-200 bg-emerald-50', tone: 'text-emerald-600' },
  caution: { icon: AlertTriangle, box: 'border-amber-200 bg-amber-50', tone: 'text-amber-600' },
  info: { icon: Info, box: 'border-navy-100 bg-navy-50', tone: 'text-azure-600' },
}

export default function PaymentPlan() {
  const navigate = useNavigate()
  const toast = useToast()
  const { data, loading, error, reload } = useAsync(() => api.getPaymentPlans())
  const [selectedId, setSelectedId] = useState(null)
  const [choice, setChoice] = useState(null)
  const [saving, setSaving] = useState(false)
  if (error) return <ErrorState message={error} onRetry={reload} />

  const policies = [...(data || [])].sort((a, b) => Number(b.can_change) - Number(a.can_change))
  const active = policies.find((p) => p.policy_id === selectedId) || policies.find((p) => p.can_change) || policies[0]
  const pendingPlan = active?.pending_change?.plan

  const confirm = async () => {
    setSaving(true)
    try {
      await api.changePaymentPlan(active.policy_id, choice.plan)
      toast(`Your ${choice.plan} plan is scheduled from ${fmtDateLong(active.renewal_due_date)}.`)
      setChoice(null)
      reload()
    } catch (e) {
      toast(e.message, 'error')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div>
      <PageHeader title="Payment Plan" subtitle="Choose how often you pay your premium, see what each plan costs, and get tips to save money."
        actions={active && <button className="btn-outline" onClick={() => navigate('/app/assistant', { state: { prompt: `Which payment plan is best for my ${active.policy_name}?` } })}><Sparkles className="h-4 w-4" />Ask AI</button>} />

      {loading ? <div className="grid gap-4 lg:grid-cols-2"><CardSkeleton /><CardSkeleton /></div> : !active ? (
        <div className="card"><EmptyState icon={CalendarClock} title="No policies yet" text="Payment plans appear here once you have a policy." /></div>
      ) : (
        <>
          {policies.length > 1 && (
            <div className="mb-5 flex flex-wrap gap-2" role="tablist" aria-label="Choose a policy">
              {policies.map((p) => (
                <button key={p.policy_id} role="tab" aria-selected={p.policy_id === active.policy_id} onClick={() => setSelectedId(p.policy_id)}
                  className={cx('rounded-xl border px-4 py-2 text-left text-sm transition', p.policy_id === active.policy_id ? 'border-azure-500 bg-azure-50 font-semibold text-navy-900' : 'border-navy-100 bg-white text-navy-600 hover:bg-navy-50')}>
                  {p.policy_name}<span className="ml-2 text-xs font-normal text-navy-400">{p.policy_number}</span>
                </button>
              ))}
            </div>
          )}

          <div className="card mb-5 p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <p className="font-semibold">{active.policy_name} <span className="text-xs font-normal text-navy-400">{active.policy_number}</span></p>
                <p className="text-sm text-navy-500">Annual premium {money2(active.premium_amount)} · next renewal {fmtDateLong(active.renewal_due_date)}</p>
              </div>
              <Badge tone="green">Current plan: {active.current_plan}</Badge>
            </div>
            {active.pending_change && (
              <p className="mt-4 flex items-start gap-2 rounded-lg bg-amber-50 p-3 text-sm text-amber-800"><CalendarClock className="mt-0.5 h-4 w-4 shrink-0" />
                A change to the <b className="mx-1">{active.pending_change.plan}</b> plan is scheduled from {fmtDateLong(active.pending_change.effective_from)}.</p>
            )}
            {!active.can_change && active.cannot_change_reason && (
              <p className="mt-4 flex items-start gap-2 rounded-lg bg-navy-50 p-3 text-sm text-navy-600"><Lock className="mt-0.5 h-4 w-4 shrink-0" />{active.cannot_change_reason}</p>
            )}
          </div>

          <h2 className="mb-3 text-lg font-semibold">Tips to save money</h2>
          <div className="mb-8 grid gap-3 lg:grid-cols-2">
            {active.recommendations.map((r, i) => {
              const s = REC_STYLE[r.kind] || REC_STYLE.info
              const Icon = s.icon
              const target = active.options.find((o) => o.plan === r.plan)
              return (
                <div key={i} className={cx('flex gap-3 rounded-xl border p-4', s.box)}>
                  <Icon className={cx('mt-0.5 h-5 w-5 shrink-0', s.tone)} />
                  <div className="flex-1">
                    <p className="font-semibold text-navy-900">{r.title}</p>
                    <p className="mt-1 text-sm text-navy-600">{r.detail}</p>
                    {r.kind === 'save' && target && active.can_change && r.plan !== pendingPlan && r.plan !== active.current_plan && (
                      <button className="btn-primary mt-3" onClick={() => setChoice(target)}>Switch to {r.plan}</button>
                    )}
                  </div>
                </div>
              )
            })}
          </div>

          <h2 className="mb-3 text-lg font-semibold">Compare plans</h2>
          <div className="mb-8 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            {active.options.map((o) => {
              const isCurrent = o.plan === active.current_plan
              const isPending = o.plan === pendingPlan
              const disabled = !o.allowed || !active.can_change || (isCurrent && !active.pending_change) || isPending
              return (
                <article key={o.plan} className={cx('card flex flex-col p-5', !o.allowed && 'opacity-70', (isCurrent || isPending) && 'ring-2 ring-azure-500')}>
                  <div className="flex items-center justify-between gap-2">
                    <p className="font-semibold">{o.plan}</p>
                    {isCurrent && <Badge tone="green">Your plan</Badge>}
                    {isPending && <Badge tone="amber">Scheduled</Badge>}
                  </div>
                  {o.allowed ? (
                    <>
                      <p className="mt-3 text-2xl font-bold text-navy-900">{money2(o.instalment_amount)}</p>
                      <p className="text-xs text-navy-400">{o.instalments_per_year} payment{o.instalments_per_year > 1 ? 's' : ''} a year</p>
                      <dl className="mt-4 space-y-1 text-sm">
                        <div className="flex justify-between"><dt className="text-navy-500">Total a year</dt><dd className="font-semibold">{money2(o.total_per_year)}</dd></div>
                        <div className="flex justify-between"><dt className="text-navy-500">Extra vs yearly</dt>
                          <dd className={cx('font-semibold', o.extra_vs_yearly > 0 ? 'text-amber-600' : 'text-emerald-600')}>{o.extra_vs_yearly > 0 ? `+${money2(o.extra_vs_yearly)}` : 'Lowest cost'}</dd></div>
                        {o.loading_pct > 0 && <p className="text-xs text-navy-400">{o.loading_pct}% loading (demo rate)</p>}
                      </dl>
                    </>
                  ) : (
                    <p className="mt-3 flex items-start gap-2 text-sm text-navy-500"><Lock className="mt-0.5 h-4 w-4 shrink-0" />{o.reason}</p>
                  )}
                  <div className="mt-auto pt-4">
                    <button className={isCurrent && active.pending_change ? 'btn-outline w-full' : 'btn-primary w-full'} disabled={disabled} onClick={() => setChoice(o)}>
                      {!o.allowed ? 'Not available' : isPending ? 'Scheduled' : isCurrent ? (active.pending_change ? 'Keep this plan' : 'Your current plan') : 'Choose this plan'}
                    </button>
                  </div>
                </article>
              )
            })}
          </div>

          <div className="grid gap-6 lg:grid-cols-2">
            <section>
              <h2 className="mb-3 text-lg font-semibold">Upcoming payments</h2>
              <div className="card divide-y divide-navy-100">
                {active.upcoming_dues.length === 0 ? <p className="p-5 text-sm text-navy-500">No upcoming payments for this policy.</p> : active.upcoming_dues.map((d, i) => (
                  <div key={i} className="flex items-center justify-between gap-3 p-4 text-sm">
                    <div><p className="font-semibold">{fmtDate(d.due_date)}</p><p className="text-xs text-navy-400">{d.plan} plan · {d.term}</p></div>
                    <p className="font-semibold">{money2(d.amount)}</p>
                  </div>
                ))}
              </div>
            </section>
            <section>
              <h2 className="mb-3 text-lg font-semibold">Conditions</h2>
              <ul className="card space-y-3 p-5 text-sm text-navy-600">
                {active.conditions.map((c, i) => <li key={i} className="flex gap-2"><Check className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />{c}</li>)}
              </ul>
            </section>
          </div>

          {active.history.length > 0 && (
            <section className="mt-8">
              <h2 className="mb-3 text-lg font-semibold">Your requests</h2>
              <div className="card divide-y divide-navy-100">
                {active.history.map((h, i) => (
                  <div key={i} className="flex flex-wrap items-center justify-between gap-2 p-4 text-sm">
                    <p><b>{h.from_plan}</b> → <b>{h.to_plan}</b></p>
                    <p className="text-navy-500">Requested {fmtDate(h.requested_at)} · starts {fmtDate(h.effective_from)}</p>
                  </div>
                ))}
              </div>
            </section>
          )}
        </>
      )}

      <ConfirmDialog open={!!choice} loading={saving} title={choice ? `Switch to the ${choice.plan} plan?` : ''} confirmLabel="Confirm change"
        message={choice && active ? `From your next renewal on ${fmtDateLong(active.renewal_due_date)} you will pay ${choice.instalments_per_year} ${choice.instalments_per_year > 1 ? 'instalments' : 'payment'} of ${money2(choice.instalment_amount)} (${money2(choice.total_per_year)} a year in total, ${choice.extra_vs_yearly > 0 ? `${money2(choice.extra_vs_yearly)} more than paying yearly` : 'the lowest cost'}). Payments already scheduled for this term do not change.` : ''}
        onClose={() => !saving && setChoice(null)} onConfirm={confirm} />
    </div>
  )
}
