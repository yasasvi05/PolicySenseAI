// Mock implementation of the API contract in services/realApi.js.
// Every function here is a stand-in for a real endpoint; nothing here talks to a server.
import * as d from './data'

const wait = (ms = 450) => new Promise((r) => setTimeout(r, ms))
const clone = (x) => JSON.parse(JSON.stringify(x))
const fmt = (s) => new Date(s).toLocaleDateString('en-GB', { day: '2-digit', month: 'long', year: 'numeric' })
const money = (n) => `₹${Number(n).toLocaleString('en-IN')}`
let profile = clone(d.customer)
const MOCK_RULES = { Health: { Yearly: 0, 'Half-yearly': 1.8, Quarterly: 2.8, Monthly: 3.2 }, Motor: { Yearly: 0 } }
const MOCK_PER = { Yearly: 1, 'Half-yearly': 2, Quarterly: 4, Monthly: 12 }
const mockPlanChanges = {}
const mockAlerts = [{ alert_key: 'mock1', risk: 'high', status: 'new', title: '3 payments totalling ₹96,000.00 in 8 minutes', created_at: new Date().toISOString().slice(0, 16),
  reasons: ['3 payments totalling ₹96,000.00 were made within 8 minutes.', 'Your usual payment is about ₹2,800.00 (mock data).'],
  transactions: [0, 1, 2].map((i) => ({ transaction_id: `m${i}`, date: new Date(Date.now() - (3 - i) * 240000).toISOString().slice(0, 16), amount: 32000, description: 'UPI payment to unknown merchant (sample)', status: 'Successful' })) }]
function mockPlanSummary(p) {
  const rules = MOCK_RULES[p.policy_type] || { Yearly: 0 }
  const pending = mockPlanChanges[p.policy_id]
  const options = Object.keys(MOCK_PER).map((plan) => {
    const n = MOCK_PER[plan]
    if (!(plan in rules)) return { plan, instalments_per_year: n, allowed: false, loading_pct: null, instalment_amount: null, total_per_year: null, extra_vs_yearly: null, reason: `${p.policy_type} policies can only be paid yearly.` }
    const inst = Math.round((p.premium_amount * (1 + rules[plan] / 100) / n) * 100) / 100
    const total = Math.round(inst * n * 100) / 100
    return { plan, instalments_per_year: n, allowed: true, loading_pct: rules[plan], instalment_amount: inst, total_per_year: total, extra_vs_yearly: Math.round((total - p.premium_amount) * 100) / 100, reason: null }
  })
  const canChange = options.filter((o) => o.allowed).length > 1
  const eff = pending?.plan || 'Yearly'
  const cur = options.find((o) => o.plan === eff)
  const rec = !canChange
    ? [{ kind: 'info', plan: null, saving: 0, title: 'Yearly payment only', detail: `${p.policy_type} policies are paid once a year, so there is no other plan to choose.` }]
    : eff !== 'Yearly' && cur.extra_vs_yearly > 0
      ? [{ kind: 'save', plan: 'Yearly', saving: cur.extra_vs_yearly, title: `Switch to Yearly and save ${money(cur.extra_vs_yearly)} a year`, detail: 'Mock data: paying once a year has the lowest total cost.' }]
      : [{ kind: 'info', plan: null, saving: 0, title: 'Yearly is already your lowest-cost plan', detail: 'Mock data: instalment plans cost slightly more in total.' }]
  return {
    policy_id: p.policy_id, policy_number: p.policy_number, policy_name: p.policy_name, policy_type: p.policy_type, policy_status: p.policy_status,
    premium_amount: p.premium_amount, renewal_due_date: p.renewal_due_date, current_plan: 'Yearly',
    pending_change: pending ? { plan: pending.plan, effective_from: pending.effective_from } : null,
    can_change: canChange, cannot_change_reason: canChange ? null : 'This policy type is paid yearly only.',
    options, upcoming_dues: [{ due_date: p.renewal_due_date, amount: (options.find((o) => o.plan === eff) || options[0]).instalment_amount, plan: eff, term: 'next term' }],
    recommendations: rec, conditions: ['A plan change takes effect at your next renewal.', 'Mock mode: rates are illustrative.'],
    history: pending ? [{ requested_at: pending.requested_at, from_plan: 'Yearly', to_plan: pending.plan, effective_from: pending.effective_from }] : [],
  }
}
let docs = clone(d.adminDocuments)

const trace = (facts, clauseCount) => [
  { step: 'FastAPI', status: 'mock', detail: 'Simulated – no request sent' },
  { step: 'PostgreSQL', status: 'mock', detail: `${facts} facts from mock data` },
  { step: 'ChromaDB', status: 'mock', detail: `${clauseCount} clause from mock data` },
  { step: 'LangChain', status: 'mock', detail: 'Not executed in mock mode' },
  { step: 'Language model', status: 'mock', detail: 'Canned answer, no model call' },
]

// TODO(backend): replaced by POST /api/assistant/query (see services/realApi.js)
function mockAnswer(message, context) {
  const m = message.toLowerCase()
  let intent = 'coverage'
  if (context?.type === 'payment' || /extra|charged|penalty|fee|charge/.test(m)) intent = 'penalty'
  else if (context?.type === 'claim' || /claim|reject/.test(m)) intent = 'claim'
  else if (context?.type === 'renewal' || /renew|miss|expire|lapse|due/.test(m)) intent = 'renewal'

  let answer, customer_sources, record, policy
  if (intent === 'penalty') {
    const p = d.payments.find((x) => x.transaction_id === (context?.id || 'TXN1001')) || d.payments[1]
    record = p
    const late = p.payment_date ? Math.round((new Date(p.payment_date) - new Date(p.due_date)) / 864e5) : null
    policy = d.clauses.late
    answer = p.late_fee
      ? `Your premium for ${p.policy_name} was due on ${fmt(p.due_date)}, but your payment was received on ${fmt(p.payment_date)}, ${late} days later. According to the late payment clause (Section 6.2), a ${money(p.late_fee)} penalty was applied.`
      : `No late fee was applied to ${p.transaction_id}. The payment was made on or before the due date.`
    customer_sources = [{ label: 'Payment Date', value: p.payment_date ? fmt(p.payment_date) : '—' }, { label: 'Due Date', value: fmt(p.due_date) }, { label: 'Days Late', value: String(late ?? '—') }, { label: 'Penalty', value: money(p.late_fee) }]
  } else if (intent === 'claim') {
    const c = d.claims.find((x) => x.claim_id === context?.id) || d.claims[0]
    record = c
    policy = d.clauses.exclusion
    answer = c.rejection_reason
      ? `Claim ${c.claim_id} for ${money(c.claim_amount)} was rejected. ${c.rejection_reason} Cosmetic procedures are not covered unless needed after an accident or for cancer treatment.`
      : `Claim ${c.claim_id} for ${money(c.claim_amount)} is currently ${c.claim_status}.`
    customer_sources = [{ label: 'Claim ID', value: c.claim_id }, { label: 'Claim Amount', value: money(c.claim_amount) }, { label: 'Status', value: c.claim_status }, ...(c.rejection_reason ? [{ label: 'Rejection Reason', value: c.rejection_reason }] : [])]
  } else if (intent === 'renewal') {
    const r = d.renewals.find((x) => x.policy_number === context?.id && x.renewal_status !== 'Renewed') || d.renewals[0]
    record = r
    policy = d.clauses.renewal
    const days = Math.ceil((new Date(r.renewal_due_date) - new Date()) / 864e5)
    answer = /miss|lapse|happen/.test(m)
      ? `If you miss the ${fmt(r.renewal_due_date)} renewal for ${r.policy_name}, you get a 30-day grace period, but no claims are payable during it. After that the policy lapses and benefits like the no-claim bonus are lost (Section 7.1).`
      : `Your ${r.policy_name} renewal is due on ${fmt(r.renewal_due_date)} (${days} days away) and the premium is ${money(r.premium_amount)}. A 30-day grace period applies afterwards (Section 7.1).`
    customer_sources = [{ label: 'Policy', value: r.policy_name }, { label: 'Renewal Due', value: fmt(r.renewal_due_date) }, { label: 'Days Remaining', value: String(days) }, { label: 'Premium', value: money(r.premium_amount) }]
  } else {
    const p = d.policies.find((x) => x.policy_number === context?.id) || d.policies[0]
    record = p
    policy = d.clauses.coverage
    answer = `${p.policy_name} provides ${money(p.coverage_amount)} of coverage. It includes in-patient hospitalisation, day-care procedures, pre/post-hospitalisation costs and an annual health check-up (Section 3.1). Exclusions such as cosmetic surgery are in Section 8.1.`
    customer_sources = [{ label: 'Policy', value: p.policy_name }, { label: 'Coverage', value: money(p.coverage_amount) }, { label: 'Premium', value: money(p.premium_amount) }, { label: 'Expiry', value: fmt(p.expiry_date) }]
  }
  return { query_id: Date.now(), answer, intent, mode: 'mock', generation: 'mock', retrieval: 'mock', grounded: true, customer_sources, customer_record: record, policy_sources: [policy], pipeline: trace(customer_sources.length, 1), latency_ms: 0 }
}

export const mockApi = {
  async login(email, password) {
    await wait(500)
    const hit = d.MOCK_USERS[email.trim().toLowerCase()]
    if (!hit || hit.password !== password) throw new Error('Incorrect email or password')
    return { access_token: 'mock-token-' + hit.user.role, token_type: 'bearer', user: hit.user }
  },
  async register({ customer_id, email, password }) {
    await wait(700)
    const c = d.adminCustomers.find((x) => x.customer_id === customer_id.toUpperCase() && x.email.toLowerCase() === email.trim().toLowerCase())
    if (!c) throw new Error("We couldn't match those details to an eligible customer record.")
    if (c.customer_id === 'CUST1001' || d.MOCK_USERS[c.email.toLowerCase()]) throw new Error('An account already exists for this customer. Please sign in instead.')
    const user = { id: Date.now(), email: c.email, role: 'customer', name: c.full_name, customer_id: c.customer_id }
    d.MOCK_USERS[c.email.toLowerCase()] = { password, user }
    return { access_token: 'mock-token-customer', token_type: 'bearer', user }
  },
  async getProfile() { await wait(); return clone(profile) },
  async updateProfile(changes) { await wait(); profile = { ...profile, ...changes }; return clone(profile) },
  async getPolicies() { await wait(); return clone(d.policies) },
  async getPayments() { await wait(); return clone(d.payments) },
  async getRenewals() { await wait(); return clone(d.renewals) },
  async getWhatIf({ policyId, scenario = 'late', days = 0, plan = 'Quarterly' }) {
    await wait()
    const p = d.policies.find((x) => x.policy_id === policyId)
    if (!p) throw new Error('Policy not found.')
    const due = p.renewal_due_date, amount = p.premium_amount
    const out = { policy_id: p.policy_id, policy_number: p.policy_number, policy_name: p.policy_name, policy_type: p.policy_type, scenario, due_date: due, amount_due: amount, defined: true, late_fee: null, total_payable: null, claims_payable: null, consequences: [], sources: [], timeline: [], bands: [] }
    if (scenario === 'switch') { const s = mockPlanSummary(clone(p)); const o = s.options.find((x) => x.plan === plan); return { ...out, plan, option: o, defined: !!o?.allowed, status: o?.allowed ? 'ok' : 'not_permitted', headline: o?.allowed ? `On the ${plan} plan you would pay ${o.instalments_per_year} time(s) a year, ${money(o.total_per_year)} in total.` : `The ${plan} plan is not permitted for this policy.`, consequences: [o?.allowed ? `Each payment is ${money(o.instalment_amount)}.` : o?.reason] } }
    if (p.policy_type === 'Health') {
      const n = scenario === 'missed' ? 31 : days
      if (n <= 0) return { ...out, status: 'on_time', late_fee: 0, total_payable: amount, claims_payable: true, headline: 'Paid on or before the due date: no late fee.', consequences: ['Mock mode: sample result.'] }
      if (n <= 30) { const fee = n <= 15 ? 500 : 1000; return { ...out, status: 'grace', late_fee: fee, total_payable: amount + fee, claims_payable: false, headline: `Paying ${n} days late adds a late fee of ${money(fee)}.`, consequences: ['No claims are payable during the grace period.'], sources: [{ document: 'Health Secure Plus', section: '6.2', title: 'Late Payment Clause' }] } }
      return { ...out, status: 'lapsed', claims_payable: false, headline: `After ${n} days the policy has lapsed.`, consequences: ['Waiting-period credits and the no-claim bonus are lost.'], sources: [{ document: 'Health Secure Plus', section: '7.1', title: 'Renewal and Grace Period' }] }
    }
    return { ...out, defined: false, status: 'not_defined', headline: 'Mock mode: start the backend for this policy type.' }
  },
  async getBankAlerts() {
    await wait()
    return mockAlerts.map((a) => ({ ...a, guidance: a.status === 'confirmed' ? [] : ['Mock mode: sample guidance. Block your card in the bank app and call the number on your card.'] }))
  },
  async reviewBankAlert(alertKey, decision) {
    await wait()
    const a = mockAlerts.find((x) => x.alert_key === alertKey)
    if (a) a.status = decision === 'me' ? 'confirmed' : 'reported'
    return { ...a }
  },
  async getPaymentPlans() { await wait(); return clone(d.policies).map(mockPlanSummary) },
  async changePaymentPlan(policyId, plan) {
    await wait()
    const p = d.policies.find((x) => x.policy_id === policyId)
    if (!p || !(plan in (MOCK_RULES[p.policy_type] || { Yearly: 0 }))) throw new Error(`The ${plan} plan is not permitted for ${p?.policy_type} policies.`)
    mockPlanChanges[policyId] = { plan, effective_from: p.renewal_due_date, requested_at: new Date().toISOString() }
    return mockPlanSummary(clone(p))
  },
  async getClaims() { await wait(); return clone(d.claims) },
  async getNotifications() { await wait(); return d.buildNotifications() },
  async queryAssistant({ message, context }) { await wait(1100); return mockAnswer(message, context) },
  async getSources() { await wait(200); return {} },
  async sendFeedback() { await wait(150); return { ok: true } },
  async getDocuments() { await wait(); return clone(docs) },
  async uploadDocument(file, policyType) {
    await wait(2200)
    const doc = { id: Date.now(), filename: file.name, policy_type: policyType, uploaded_at: new Date().toISOString(), chunk_count: 20 + (Math.round(file.size / 4000) % 40), status: 'Indexed', detail: 'Simulated indexing (mock mode) – nothing was embedded.' }
    docs = [doc, ...docs]
    const steps = ['Upload PDF', 'Extract Text', 'Chunk Document', 'Generate Embeddings', 'Store in ChromaDB', 'Ready for Retrieval'].map((name) => ({ name, done: true }))
    return { ...doc, steps }
  },
  async deleteDocument(id) { await wait(400); docs = docs.filter((x) => x.id !== id) },
  async getCustomers() { await wait(); return clone(d.adminCustomers) },
  async getCustomer(id) {
    await wait()
    const c = d.adminCustomers.find((x) => x.customer_id === id)
    if (!c) throw new Error('Customer not found')
    const rahul = id === 'CUST1001'
    return { customer: { ...d.customer, customer_id: id, full_name: c.full_name, email: c.email, city: c.city, kyc_status: c.kyc_status }, policies: rahul ? clone(d.policies) : clone(d.policies.slice(0, c.active_policies)), payments: rahul ? clone(d.payments) : [], claims: rahul ? clone(d.claims) : [], renewals: rahul ? clone(d.renewals) : [] }
  },
  async getAnalytics() { await wait(); return clone(d.analytics) },
  async getQualityReport() {
    await wait()
    return {
      period_days: 30, domain: 'all', include_demo: false, low_score_threshold: 0.3,
      summary: { answers: 42, rated: 18, rating_coverage_pct: 42.9, helpful_pct: 83.3, unanswered: 5, unanswered_pct: 11.9, retrieval_hit_pct: 88.1, avg_top_score: 0.52, avg_latency_ms: 1100, avg_reading_ease: 52.4, avg_words: 58 },
      satisfaction: { trend: ['03 Nov', '10 Nov', '17 Nov', '24 Nov', '01 Dec', '08 Dec', '15 Dec', '22 Dec'].map((week, i) => ({ week, rated: 2 + i, helpful_pct: 70 + i * 3 })),
        by_domain: [{ name: 'insurance', answers: 24, rated: 10, helpful_pct: 80 }, { name: 'banking', answers: 18, rated: 8, helpful_pct: 87.5 }],
        by_intent: [{ name: 'penalty', answers: 12, rated: 6, helpful_pct: 83.3 }, { name: 'renewal', answers: 9, rated: 4, helpful_pct: 100 }], by_model: [] },
      unanswered: [{ question: 'What is my credit score?', count: 3, domain: 'banking', intent: 'card', reason: 'The assistant said the information is not available', last_asked: '2026-12-18T10:00', suggestion: 'Add or improve a banking policy document about cards.' }],
      retrieval_issues: [{ query_id: 1, question: 'When is my renewal due?', domain: 'insurance', intent: 'renewal', issue: 'Customer said: Wrong policy clause', comment: 'Sample data', top_score: 0.41, retrieved: [{ section: '7.1', title: 'Renewal and Grace Period', score: 0.41 }], created_at: '2026-12-18T10:00' }],
      retrieval: { scored_answers: 38, hit_pct: 88.1, avg_top_score: 0.52, record_found_pct: 93, human_ok_pct: 94.4, human_rated: 18, flagged: 1, note: 'Sample data (mock mode). Start the backend to see real figures.' },
      quality: { reasons: [{ reason: 'wrong_clause', label: 'Wrong policy clause', count: 1 }, { reason: 'hard_to_understand', label: 'Hard to understand', count: 2 }],
        by_model: [{ model: 'openai/gpt-oss-120b', provider: 'groq', answers: 42, rated: 18, helpful_pct: 83.3, avg_latency_ms: 1100, avg_words: 58, avg_reading_ease: 52.4 }], model_answers: 42 },
    }
  },
}
