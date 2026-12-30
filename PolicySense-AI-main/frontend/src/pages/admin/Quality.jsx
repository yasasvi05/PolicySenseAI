import { useState } from 'react'
import { AlertTriangle, FileQuestion, Gauge, MessageSquareWarning, SearchCheck, SmilePlus, ThumbsUp } from 'lucide-react'
import { api } from '../../services'
import { useAsync } from '../../hooks/useAsync'
import { AreaTrend, Bars, ChartCard } from '../../components/Charts'
import { Badge, EmptyState, ErrorState, PageHeader, Skeleton, StatCard } from '../../components/ui'
import { fmtDate } from '../../utils'

const pct = (v) => (v == null ? '—' : `${v}%`)
const num = (v, d = 0) => (v == null ? '—' : Number(v).toFixed(d))

function Table({ head, children, empty }) {
  return (
    <div className="card overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead className="border-b border-navy-100 text-xs uppercase tracking-wide text-navy-400"><tr>{head.map((h) => <th key={h} className="px-4 py-3 font-semibold">{h}</th>)}</tr></thead>
        <tbody className="divide-y divide-navy-100">{children}</tbody>
      </table>
      {empty && <p className="p-5 text-sm text-navy-500">{empty}</p>}
    </div>
  )
}

export default function Quality() {
  const [days, setDays] = useState(30)
  const [domain, setDomain] = useState('all')
  const [includeDemo, setIncludeDemo] = useState(false)
  const { data, loading, error, reload } = useAsync(() => api.getQualityReport({ days, domain, includeDemo }), [days, domain, includeDemo])
  if (error) return <ErrorState message={error} onRetry={reload} />
  const s = data?.summary
  const r = data?.retrieval

  return (
    <div>
      <PageHeader title="Quality & Feedback" subtitle="How customers rate the answers, what the assistant could not answer, and how well retrieval is working."
        actions={(
          <div className="flex flex-wrap items-center gap-2">
            <select className="input py-1.5 text-sm" value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Period">
              <option value={7}>Last 7 days</option><option value={30}>Last 30 days</option><option value={90}>Last 90 days</option>
            </select>
            <select className="input py-1.5 text-sm" value={domain} onChange={(e) => setDomain(e.target.value)} aria-label="Domain">
              <option value="all">All domains</option><option value="insurance">Insurance</option><option value="banking">Banking</option>
            </select>
            <label className="flex items-center gap-1.5 text-xs text-navy-500"><input type="checkbox" checked={includeDemo} onChange={(e) => setIncludeDemo(e.target.checked)} />Include demo logs</label>
          </div>
        )} />

      <div className="mb-6 grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        <StatCard icon={MessageSquareWarning} label="Answers" value={s?.answers ?? '—'} hint={s ? `${pct(s.rating_coverage_pct)} rated by customers (${s.rated})` : ''} loading={loading} />
        <StatCard icon={SmilePlus} label="Customer satisfaction" value={pct(s?.helpful_pct)} hint="Share of rated answers marked helpful" loading={loading} />
        <StatCard icon={SearchCheck} label="Retrieval hit rate" value={pct(s?.retrieval_hit_pct)} hint="Answers where a clause above the similarity threshold was found" loading={loading} />
        <StatCard icon={FileQuestion} label="Unanswered" value={pct(s?.unanswered_pct)} hint={s ? `${s.unanswered} answers could not use real information` : ''} loading={loading} />
        <StatCard icon={Gauge} label="Reading ease" value={num(s?.avg_reading_ease, 1)} hint="Flesch score, higher is simpler (60+ is plain English)" loading={loading} />
        <StatCard icon={ThumbsUp} label="Average response time" value={s?.avg_latency_ms == null ? '—' : `${(s.avg_latency_ms / 1000).toFixed(1)} s`} hint={s ? `${num(s.avg_words, 0)} words per answer on average` : ''} loading={loading} />
      </div>

      {loading ? <Skeleton className="h-64 rounded-2xl" /> : data.summary.answers === 0 ? (
        <div className="card"><EmptyState icon={MessageSquareWarning} title="No customer answers in this period yet" text="Ask a few questions as a customer and rate the answers. Demo logs created at install time are left out unless you tick 'Include demo logs'." /></div>
      ) : (
        <>
          <div className="mb-6 grid gap-4 lg:grid-cols-2">
            <ChartCard title="Satisfaction by week" subtitle="Share of rated answers marked helpful" height={240}><AreaTrend data={data.satisfaction.trend} x="week" y="helpful_pct" /></ChartCard>
            <ChartCard title="Why answers were marked not correct" subtitle="Reasons chosen by customers" height={240}>
              {data.quality.reasons.length ? <Bars horizontal data={data.quality.reasons.map((x) => ({ name: x.label, value: x.count }))} /> : <p className="p-6 text-sm text-navy-500">No “not correct” ratings yet.</p>}
            </ChartCard>
          </div>

          <section className="mb-8">
            <h2 className="mb-1 text-lg font-semibold">Retrieval accuracy</h2>
            <p className="mb-3 text-sm text-navy-500">Three views of the same question. None of them alone is the full picture.</p>
            <div className="grid gap-4 md:grid-cols-3">
              <div className="card p-5"><p className="text-xs font-semibold uppercase text-navy-400">Live proxy</p><p className="mt-1 text-2xl font-bold">{pct(r.hit_pct)}</p>
                <p className="mt-1 text-xs text-navy-500">Policy clause found above similarity {data.low_score_threshold} ({r.scored_answers} answers scored). Average top score {num(r.avg_top_score, 2)}. Customer record found for {pct(r.record_found_pct)} of answers.</p></div>
              <div className="card p-5"><p className="text-xs font-semibold uppercase text-navy-400">Customers' check</p><p className="mt-1 text-2xl font-bold">{pct(r.human_ok_pct)}</p>
                <p className="mt-1 text-xs text-navy-500">Rated answers NOT flagged as a wrong clause or wrong record ({r.flagged} flagged of {r.human_rated} rated).</p></div>
              <div className="card p-5"><p className="text-xs font-semibold uppercase text-navy-400">Offline test set</p><p className="mt-1 text-2xl font-bold">evaluate.py</p>
                <p className="mt-1 text-xs text-navy-500">{r.note}</p></div>
            </div>
          </section>

          <section className="mb-8">
            <h2 className="mb-3 text-lg font-semibold">Quality by model</h2>
            <Table head={['Model', 'Answers', 'Rated', 'Helpful', 'Avg response', 'Avg words', 'Reading ease']}>
              {data.quality.by_model.map((m) => (
                <tr key={m.provider}><td className="px-4 py-3 font-medium">{m.model}{m.provider === 'template-fallback' && <Badge tone="amber" className="ml-2">Fallback</Badge>}</td><td className="px-4 py-3">{m.answers}</td><td className="px-4 py-3">{m.rated}</td>
                  <td className="px-4 py-3">{pct(m.helpful_pct)}</td><td className="px-4 py-3">{m.avg_latency_ms == null ? '—' : `${(m.avg_latency_ms / 1000).toFixed(1)} s`}</td><td className="px-4 py-3">{num(m.avg_words, 0)}</td><td className="px-4 py-3">{num(m.avg_reading_ease, 1)}</td></tr>))}
            </Table>
          </section>

          <section className="mb-8">
            <h2 className="mb-3 text-lg font-semibold">Frequently unanswered questions</h2>
            <Table head={['Question', 'Times', 'Domain', 'Why', 'Suggested fix']} empty={data.unanswered.length ? null : 'Every answer used real information from the records or policies.'}>
              {data.unanswered.map((u, i) => (
                <tr key={i}><td className="px-4 py-3 font-medium">{u.question}</td><td className="px-4 py-3">{u.count}</td><td className="px-4 py-3 capitalize">{u.domain}</td><td className="px-4 py-3 text-navy-600">{u.reason}</td><td className="px-4 py-3 text-navy-600">{u.suggestion}</td></tr>))}
            </Table>
          </section>

          <section className="mb-8">
            <h2 className="mb-3 text-lg font-semibold">Flagged retrieval results</h2>
            {data.retrieval_issues.length === 0 ? <div className="card p-5 text-sm text-navy-500">No answers have been flagged for a wrong clause, a wrong record or a weak match.</div> : (
              <div className="grid gap-3 lg:grid-cols-2">
                {data.retrieval_issues.map((x) => (
                  <article key={x.query_id} className="card p-4 text-sm">
                    <div className="flex items-start justify-between gap-2"><p className="font-semibold">{x.question}</p><Badge tone="amber">{x.domain}</Badge></div>
                    <p className="mt-1 flex items-center gap-1.5 text-amber-700"><AlertTriangle className="h-4 w-4" />{x.issue}</p>
                    {x.comment && <p className="mt-2 rounded-lg bg-navy-50 p-2 text-navy-600">“{x.comment}”</p>}
                    <p className="mt-3 text-xs font-semibold uppercase text-navy-400">Retrieved clauses</p>
                    {x.retrieved.length === 0 ? <p className="text-navy-500">None</p> : <ul className="mt-1 space-y-0.5">{x.retrieved.map((c, i) => <li key={i} className="text-navy-600">{c.title}{c.section && ` · Section ${c.section}`}{c.score != null && <span className="text-navy-400"> · similarity {c.score}</span>}</li>)}</ul>}
                    <p className="mt-2 text-xs text-navy-400">{fmtDate(x.created_at)} · intent: {x.intent}</p>
                  </article>))}
              </div>
            )}
          </section>

          <section>
            <h2 className="mb-3 text-lg font-semibold">Satisfaction by topic and domain</h2>
            <div className="grid gap-4 lg:grid-cols-2">
              {[['Topic', data.satisfaction.by_intent], ['Domain', data.satisfaction.by_domain]].map(([label, rows]) => (
                <Table key={label} head={[label, 'Answers', 'Rated', 'Helpful']}>
                  {rows.map((g) => <tr key={g.name}><td className="px-4 py-3 font-medium capitalize">{g.name}</td><td className="px-4 py-3">{g.answers}</td><td className="px-4 py-3">{g.rated}</td><td className="px-4 py-3">{pct(g.helpful_pct)}</td></tr>)}
                </Table>))}
            </div>
          </section>
        </>
      )}
    </div>
  )
}
