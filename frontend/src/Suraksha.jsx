import React, { useEffect, useState } from 'react'
import { PAYTM_URL, SARVAM_URL } from './config.js'
import './suraksha.css'

// Suraksha Gullak: the customer-side twin of the merchant buddy. A small spending pocket in the Paytm wallet
// (bank account hidden), an AI scam shield scored before every payment, and round-up savings into a gullak.
// Every number and decision comes from the Paytm service (/suraksha/*); this screen only shows and speaks it.

const API = `${PAYTM_URL}/suraksha`
const inr = (n) => '₹' + Number(n || 0).toLocaleString('en-IN')

async function call(path, body) {
  const r = await fetch(`${API}${path}`, body === undefined ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  })
  const j = await r.json().catch(() => null)
  if (!r.ok) throw Object.assign(new Error(`HTTP ${r.status}`), { body: j })
  return j
}

const PRESETS = [
  { id: 'sabzi', label: { hi: 'सब्ज़ी वाला ₹184', en: 'Sabzi wala ₹184' }, vpa: 'ramesh.sabzi@upi', amount: 184, note: 'sabzi', screen: false, hour: 10 },
  { id: 'chemist', label: { hi: 'नया केमिस्ट ₹1,640', en: 'New chemist ₹1,640' }, vpa: 'new.chemist@upi', amount: 1640, note: 'dawai', screen: false, hour: 11 },
  { id: 'cbi', label: { hi: '"CBI अफ़सर" का कॉल ₹2,500', en: '"CBI officer" call ₹2,500' }, vpa: 'cbi.verification@upi', amount: 2500,
    note: 'Main CBI officer bol raha hoon, aap digital arrest mein ho, abhi pay karo warna arrest', screen: true, hour: 21 },
  { id: 'kyc', label: { hi: 'KYC बंद होने का मैसेज ₹1,999', en: 'KYC expiry message ₹1,999' }, vpa: 'kyc.update.help@upi', amount: 1999,
    note: 'Aapka KYC expire ho gaya, account band ho jayega, turant update karein', screen: true, hour: 19 },
]

const T = {
  hi: { mode: 'सुरक्षा मोड चालू', wallet: 'वॉलेट', bank: 'बैंक खाता', hidden: 'छिपा हुआ', gullak: 'गुल्लक', pay: 'पेमेंट करें',
    to: 'किसे (UPI ID)', amount: 'रकम', note: 'किस लिए / क्या कहा गया?', screen: 'स्क्रीन शेयर चालू है', try: 'आज़माइए',
    paid: 'पेमेंट हो गया', saved: 'गुल्लक में बचाए', safe: 'रद्द करें (सुरक्षित)', know: 'मैं इन्हें जानता/जानती हूँ, भेजें',
    stop: 'रुकिए!', paused: 'पेमेंट रोक दिया गया', cancelPay: 'पेमेंट रद्द करें', release: 'रोक हटाएँ', family: 'परिवार को अलर्ट भेजा',
    sweep: 'महीने के आख़िर में बचत', topup: 'वॉलेट भरें', proj: '1 साल में (अनुमान)', cancelled: 'पेमेंट रद्द, पैसा सुरक्षित', short: 'वॉलेट में कम पैसे' },
  en: { mode: 'Suraksha Mode ON', wallet: 'Wallet', bank: 'Bank account', hidden: 'Hidden', gullak: 'Gullak', pay: 'Pay',
    to: 'To (UPI ID)', amount: 'Amount', note: 'What for / what were you told?', screen: 'Screen sharing is on', try: 'Try',
    paid: 'Payment done', saved: 'saved to your gullak', safe: 'Cancel (safe)', know: 'I know them, pay',
    stop: 'Stop!', paused: 'Payment paused', cancelPay: 'Cancel payment', release: 'Release payment', family: 'Family alerted',
    sweep: 'Month-end sweep', topup: 'Top up wallet', proj: 'In 1 year (illustrative)', cancelled: 'Payment cancelled, money safe', short: 'Not enough in wallet' },
}

async function speakText(text, lang, on) {
  if (!on || !text) return
  try {
    const r = await fetch(`${SARVAM_URL}/tts`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text, language_code: lang === 'en' ? 'en-IN' : 'hi-IN' }) })
    const j = await r.json()
    if (j?.audio_base64 && j?.source !== 'mock') { await new Audio(`data:audio/wav;base64,${j.audio_base64}`).play(); return }
  } catch { /* fall back to the browser voice */ }
  if ('speechSynthesis' in window) {
    const u = new SpeechSynthesisUtterance(text)
    u.lang = lang === 'en' ? 'en-IN' : 'hi-IN'
    window.speechSynthesis.cancel()
    window.speechSynthesis.speak(u)
  }
}

export default function Suraksha() {
  const [lang, setLang] = useState('hi')
  const [voice, setVoice] = useState(true)
  const [w, setW] = useState(null)
  const [form, setForm] = useState({ vpa: '', amount: '', note: '', screen: false, hour: 11 })
  const [res, setRes] = useState(null)
  const [risk, setRisk] = useState(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const t = T[lang]

  const load = () => call('/wallet').then(setW).catch(() => setErr('Paytm service is not reachable. Start it with python run.py.'))
  useEffect(() => { load() }, [])

  const body = (extra = {}) => ({ payee_vpa: form.vpa, amount_inr: Number(form.amount), note: form.note,
    screen_sharing: form.screen, hour: form.hour, ...extra })

  async function run(fn) {
    setBusy(true); setErr('')
    try { await fn() } catch (e) { setErr(e.body?.error?.message || e.message) } finally { setBusy(false) }
  }

  const submit = (extra) => run(async () => {
    const out = await call('/pay', body(extra))
    setRes(out); setRisk(out.risk || risk); setW(out.wallet)
    if (out.risk?.warning) speakText(out.risk.warning[lang], lang, voice)
    if (out.status === 'PAID') speakText(lang === 'en' ? `Paid. ${inr(out.roundup.inr)} saved to your gullak.` : `पेमेंट हो गया। ${out.roundup.inr} रुपये गुल्लक में बचाए।`, lang, voice)
  })
  const choose = (p) => { setForm({ vpa: p.vpa, amount: String(p.amount), note: p.note, screen: p.screen, hour: p.hour }); setRes(null); setRisk(null) }
  const heed = () => run(async () => {
    const out = await call('/cancel', { payee_vpa: form.vpa, amount_inr: Number(form.amount), risk_score: risk?.score || 0 })
    setRes(out); setW(out.wallet)
  })
  const hold = (action) => run(async () => {
    const out = await call(`/holds/${res.hold.hold_id}/${action}`, {})
    if (out.status === 'STILL_COOLING_OFF') { setRes({ ...res, minutesLeft: out.minutes_left }); return }
    setRes(out); setW(out.wallet)
  })
  const simple = (path, b) => run(async () => { const out = await call(path, b); setW(out.wallet); setRes(null) })
  const reset = () => run(async () => { await call('/reset', {}); setRes(null); setRisk(null); await load() })

  const level = risk?.level
  return (
    <div className="cc sg">
      <header className="cc-top">
        <span className="sg-brand">🛡️ <b>Suraksha Gullak</b></span>
        <div className="cc-title"><span className="cc-by">Spend safely from the Paytm wallet. What you don't spend grows.</span></div>
        <div className="cc-r">
          <a className="sg-link" href="#" onClick={(e) => { e.preventDefault(); window.location.hash = ''; window.location.reload() }}>← Merchant Buddy</a>
          <div className="mode">
            <button className={lang === 'hi' ? 'on' : ''} onClick={() => setLang('hi')}>हिंदी</button>
            <button className={lang === 'en' ? 'on' : ''} onClick={() => setLang('en')}>EN</button>
          </div>
          <button className="reset" onClick={() => setVoice(!voice)}>{voice ? '🔊' : '🔇'}</button>
          <button className="reset" onClick={reset}>Reset</button>
        </div>
      </header>

      <main className="sg-grid">
        <section className="sg-left">
          <div className="phone">
            <div className="notch" />
            <div className="sg-status"><span>12:15</span><span>📶 🔋</span></div>
            <div className="content sg-content">
              <div className="sg-user">
                <div><b>{w?.name || '…'}</b><small>{w ? `${w.age} · ${w.city}` : ''}</small></div>
                <span className="sg-pill">🛡️ {t.mode}</span>
              </div>

              <div className="sg-bal">
                <div><small>{t.wallet}</small><b>{inr(w?.wallet_inr)}</b><small>/ {inr(w?.wallet_limit_inr)}</small></div>
                <div><small>{t.gullak}</small><b className="g">{inr(w?.gullak?.balance_inr)}</b><small>{t.proj}: {inr(w?.gullak?.projected_1y_inr)}</small></div>
                <div><small>{t.bank}</small><b>🔒</b><small>{t.hidden}</small></div>
              </div>

              <div className="sg-try"><small>{t.try}:</small>
                {PRESETS.map((p) => <button key={p.id} onClick={() => choose(p)}>{p.label[lang]}</button>)}
              </div>

              <div className="sg-form">
                <label>{t.to}<input value={form.vpa} onChange={(e) => setForm({ ...form, vpa: e.target.value })} placeholder="name@upi" /></label>
                <label>{t.amount}<input type="number" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} placeholder="₹" /></label>
                <label>{t.note}<input value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} /></label>
                <label className="chk"><input type="checkbox" checked={form.screen} onChange={(e) => setForm({ ...form, screen: e.target.checked })} />{t.screen}</label>
                <button className="sg-pay" disabled={busy || !form.vpa || !Number(form.amount)} onClick={() => submit()}>{t.pay} {form.amount ? inr(form.amount) : ''}</button>
              </div>

              {res?.status === 'PAID' && <div className="sg-card ok">✅ {t.paid}: {inr(res.payment.amount_inr)} → {res.payment.payee_name}
                {res.roundup?.inr > 0 && <div className="sub">🪙 {inr(res.roundup.inr)} {t.saved} · {res.roundup.reason}</div>}</div>}
              {res?.status === 'WARNING' && <div className="sg-card warn">⚠️ {risk.warning[lang]}
                <div className="btns"><button className="safe" onClick={heed}>{t.safe}</button><button onClick={() => submit({ acknowledged: true })}>{t.know}</button></div></div>}
              {res?.status === 'CANCELLED' && <div className="sg-card ok">🛡️ {t.cancelled}</div>}
              {res?.status === 'INSUFFICIENT_WALLET' && <div className="sg-card warn">🔒 {res.message[lang]}</div>}

              <div className="sg-row">
                <button onClick={() => simple('/top-up', { amount_inr: 2000 })}>{t.topup}</button>
                <button onClick={() => simple('/sweep', {})}>{t.sweep}</button>
              </div>
              {err && <div className="sg-card warn">{err}</div>}
            </div>
            {res?.status === 'COOLING_OFF' && (
              <div className="sg-stop">
                <div className="big">✋ {t.stop}</div>
                <p>{risk.warning[lang]}</p>
                <div className="timer">{t.paused} · {res.minutesLeft ?? w?.settings?.cooling_off_min} min</div>
                {res.family_alert && <div className="fam">📲 {t.family}: {res.family_alert.to}</div>}
                <button className="safe" onClick={() => hold('cancel')}>{t.cancelPay}</button>
                <button className="ghost" onClick={() => hold('release')}>{t.release}</button>
              </div>
            )}
            <div className="home-ind" />
          </div>
        </section>

        <section className="sg-panel">
          <div className="sg-box">
            <h3>AI scam shield</h3>
            <p className="muted">Scored before every payment. Each point is a named rule, not a guess.</p>
            {risk ? (<>
              <div className={`sg-gauge ${level}`}>
                <span className="mk" style={{ left: `${risk.score}%` }} />
                <i style={{ left: `${risk.thresholds.medium}%` }} /><i style={{ left: `${risk.thresholds.high}%` }} />
              </div>
              <div className="sg-score"><b>{risk.score}</b>/100 · <span className={`lvl ${level}`}>{level}</span> → {
                { PAY: 'pay', WARN: 'spoken warning, ask again', COOL_OFF: 'cooling-off pause + family alert' }[risk.action]}</div>
              <ul className="sg-sig">
                {risk.signals.length === 0 && <li className="none">No risk signals: known payee, usual amount.</li>}
                {risk.signals.map((s) => <li key={s.key}><span className="pts">+{s.points}</span><div><b>{s.label}</b><small>{s.detail}</small></div></li>)}
              </ul>
            </>) : <p className="muted">Pick a "Try" payment on the phone to see the shield work.</p>}
          </div>

          <div className="sg-box">
            <h3>Impact</h3>
            <div className="sg-stats">
              <div><b>{w?.stats.payments ?? 0}</b><small>payments</small></div>
              <div><b>{w?.stats.warnings ?? 0}</b><small>warnings</small></div>
              <div><b>{w?.stats.heeded ?? 0}</b><small>heeded</small></div>
              <div><b>{inr(w?.stats.protected_inr)}</b><small>protected</small></div>
              <div><b>{inr(w?.stats.roundups_inr)}</b><small>round-ups saved</small></div>
              <div><b>{inr(w?.stats.swept_inr)}</b><small>swept to gullak</small></div>
            </div>
          </div>

          <div className="sg-box">
            <h3>Recent activity</h3>
            <ul className="sg-hist">
              {(w?.alerts || []).map((a, i) => <li key={'a' + i} className="alert">📲 Family alert to {a.to}: {a.text}</li>)}
              {(w?.history || []).slice(0, 8).map((p) => <li key={p.id}><span className={`st ${p.status}`}>{p.status}</span> {inr(p.amount_inr)} → {p.payee_name}{p.roundup_inr ? ` · 🪙 ${inr(p.roundup_inr)}` : ''}</li>)}
              {!w?.history?.length && !w?.alerts?.length && <li className="none">Nothing yet.</li>}
            </ul>
          </div>
          <p className="sg-note">{w?.disclaimer}. Savings would sit in a liquid fund in the user's own name via Paytm Money; return shown is illustrative.</p>
        </section>
      </main>
    </div>
  )
}
