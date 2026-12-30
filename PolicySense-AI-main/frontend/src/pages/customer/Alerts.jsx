import { useState } from 'react'
import { AlertTriangle, Check, Info, ShieldAlert, ShieldCheck } from 'lucide-react'
import { api } from '../../services'
import { useToast } from '../../context/ToastContext'
import { useAsync } from '../../hooks/useAsync'
import { Badge, CardSkeleton, EmptyState, ErrorState, PageHeader } from '../../components/ui'
import { cx, fmtDate } from '../../utils'

const money2 = (n) => `₹${Number(n).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
const RISK = {
  high: { tone: 'red', box: 'border-red-200', label: 'High risk', icon: ShieldAlert, color: 'text-red-600' },
  medium: { tone: 'amber', box: 'border-amber-200', label: 'Medium risk', icon: AlertTriangle, color: 'text-amber-600' },
  low: { tone: 'blue', box: 'border-navy-100', label: 'Low risk', icon: Info, color: 'text-azure-600' },
}

export default function Alerts() {
  const toast = useToast()
  const [showReviewed, setShowReviewed] = useState(false)
  const [busy, setBusy] = useState(null)
  const { data, loading, error, reload } = useAsync(() => api.getBankAlerts(showReviewed), [showReviewed])
  if (error) return <ErrorState message={error} onRetry={reload} />
  const alerts = data || []

  const decide = async (a, decision) => {
    setBusy(a.alert_key)
    try {
      await api.reviewBankAlert(a.alert_key, decision)
      toast(decision === 'me' ? 'Thanks, we have marked this as you.' : 'Thanks. Please follow the steps shown below.', decision === 'me' ? 'info' : 'error')
      reload()
    } catch (e) {
      toast(e.message, 'error')
    } finally {
      setBusy(null)
    }
  }

  return (
    <div>
      <PageHeader title="Security Alerts" subtitle="Payments that look unusual compared with your own spending. Please confirm whether they were you."
        actions={<label className="flex items-center gap-1.5 text-sm text-navy-500"><input type="checkbox" checked={showReviewed} onChange={(e) => setShowReviewed(e.target.checked)} />Show reviewed</label>} />

      {loading ? <CardSkeleton /> : alerts.length === 0 ? (
        <div className="card"><EmptyState icon={ShieldCheck} title="Nothing unusual found" text="We checked your last 30 days of payments against your usual spending and found nothing that stands out." /></div>
      ) : (
        <div className="space-y-4">
          {alerts.map((a) => {
            const s = RISK[a.risk] || RISK.low
            const Icon = s.icon
            return (
              <article key={a.alert_key} className={cx('card border p-5', s.box)}>
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="flex items-start gap-3">
                    <Icon className={cx('mt-0.5 h-6 w-6 shrink-0', s.color)} />
                    <div><h2 className="text-lg font-semibold">{a.title}</h2><p className="text-xs text-navy-400">Latest payment {fmtDate(a.created_at)}</p></div>
                  </div>
                  <div className="flex gap-2"><Badge tone={s.tone}>{s.label}</Badge>
                    {a.status === 'confirmed' && <Badge tone="green">You confirmed this</Badge>}
                    {a.status === 'reported' && <Badge tone="red">Reported as not you</Badge>}</div>
                </div>

                <ul className="mt-3 space-y-1.5 text-sm text-navy-600">{a.reasons.map((r, i) => <li key={i} className="flex gap-2"><Check className="mt-0.5 h-4 w-4 shrink-0 text-navy-300" />{r}</li>)}</ul>

                <div className="mt-4 overflow-x-auto rounded-xl border border-navy-100">
                  <table className="w-full text-left text-sm">
                    <thead className="bg-navy-50 text-xs uppercase text-navy-400"><tr><th className="px-3 py-2">When</th><th className="px-3 py-2">Details</th><th className="px-3 py-2 text-right">Amount</th></tr></thead>
                    <tbody className="divide-y divide-navy-100">
                      {a.transactions.map((t) => (
                        <tr key={t.transaction_id}><td className="px-3 py-2 whitespace-nowrap">{fmtDate(t.date)} {new Date(t.date).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' })}</td>
                          <td className="px-3 py-2">{t.description}<span className="ml-2 text-xs text-navy-400">{t.status}</span></td><td className="px-3 py-2 text-right font-semibold">{money2(t.amount)}</td></tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {a.status === 'new' && (
                  <div className="mt-4 flex flex-wrap gap-2">
                    <button className="btn-outline" disabled={busy === a.alert_key} onClick={() => decide(a, 'me')}>This was me</button>
                    <button className="btn-primary" disabled={busy === a.alert_key} onClick={() => decide(a, 'not_me')}>This was not me</button>
                  </div>
                )}
                {a.status === 'reported' && a.guidance?.length > 0 && (
                  <div className="mt-4 rounded-xl bg-red-50 p-4 text-sm text-red-900">
                    <p className="font-semibold">What to do now</p>
                    <ol className="mt-2 list-decimal space-y-1.5 pl-5">{a.guidance.map((g, i) => <li key={i}>{g}</li>)}</ol>
                    <button className="mt-3 text-xs font-medium underline" onClick={() => decide(a, 'me')}>Actually, this was me</button>
                  </div>
                )}
              </article>
            )
          })}
        </div>
      )}
      <p className="mt-6 text-xs text-navy-400">How this works: each payment is compared with your own earlier payments. It is a screening check to help you spot problems early, not a decision that anything is fraud. No payment is blocked.</p>
    </div>
  )
}
