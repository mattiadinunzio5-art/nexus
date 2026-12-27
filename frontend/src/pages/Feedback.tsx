import { useState } from 'react';
import { api, type FeedbackInput, type FeedbackItem } from '../api/client';
import { Button } from '../components/ui/Button';
import { Card } from '../components/ui/Card';
import { Field, Input, Select, Textarea } from '../components/ui/Form';
import { ErrorBox, Loading } from '../components/ui/States';
import { useAsync } from '../lib/useAsync';

/**
 * Modulo di feedback strutturato (validazione con utilizzatori esterni). È una pagina pubblica: chi riceve un rapporto
 * di NEXUS per email apre /feedback (eventualmente con ?da=… e ?tema=…) e risponde senza creare un account.
 */

type Lang = 'it' | 'en';

const T = {
  it: {
    title: 'Come è andata con NEXUS?',
    intro: "Bastano tre minuti. Le risposte servono a capire dove NEXUS aiuta davvero e dove sbaglia; le legge solo chi sviluppa NEXUS.",
    you: 'Chi sei (facoltativo)', name: 'Nome', email: 'Email', role: 'Ruolo', affiliation: 'Università o ente',
    roles: { docente: 'Docente', ricercatore: 'Ricercatore/ricercatrice', dottorando: 'Dottorando/a', studente: 'Studente/studentessa', altro: 'Altro' },
    subject: 'Che cosa hai visto o usato', subjectHint: 'Es. il rapporto sulla Mutual Security Agency, la demo, un tuo progetto.',
    tried: '1. Che cosa hai provato a fare?', helped: '2. Che cosa ti è servito di più?',
    wrong: '3. Dove ha sbagliato o ti ha fatto perdere tempo?', wrongHint: 'Un fatto, una cifra, una citazione, una fonte mancante: più è preciso, più è utile.',
    missing: '4. Che cosa manca perché tu lo usi nel tuo lavoro?',
    useAgain: '5. Lo useresti di nuovo?', yes: 'Sì', maybe: 'Forse', no: 'No',
    usefulness: 'Utilità per il tuo lavoro', accuracy: 'Affidabilità di fatti e citazioni', scale: '1 = per niente, 5 = molto',
    value: '6. Quanto varrebbe per te?', valueHint: 'In euro al mese o all\'anno, per te o per il tuo dipartimento; anche «niente» è una risposta utile.',
    contact: 'Potete ricontattarmi per approfondire', send: 'Invia', sending: 'Invio…',
    need: 'Rispondi ad almeno una domanda.',
    thanks: 'Grazie! Il tuo feedback è arrivato.', thanksBody: 'Lo leggeremo con attenzione. Se hai lasciato l\'email e hai dato il permesso, potremmo scriverti per qualche domanda in più.',
    other: 'Italiano · English',
  },
  en: {
    title: 'How did NEXUS work for you?',
    intro: 'It takes three minutes. Your answers show where NEXUS really helps and where it gets things wrong; only the NEXUS developers read them.',
    you: 'About you (optional)', name: 'Name', email: 'Email', role: 'Role', affiliation: 'University or institution',
    roles: { docente: 'Professor/lecturer', ricercatore: 'Researcher', dottorando: 'PhD student', studente: 'Student', altro: 'Other' },
    subject: 'What did you see or use', subjectHint: 'E.g. the Mutual Security Agency report, the demo, your own project.',
    tried: '1. What did you try to do?', helped: '2. What helped you most?',
    wrong: '3. Where did it get things wrong or waste your time?', wrongHint: 'A fact, a figure, a citation, a missing source: the more precise, the more useful.',
    missing: '4. What is missing for you to use it in your work?',
    useAgain: '5. Would you use it again?', yes: 'Yes', maybe: 'Maybe', no: 'No',
    usefulness: 'Usefulness for your work', accuracy: 'Reliability of facts and citations', scale: '1 = not at all, 5 = very',
    value: '6. What would it be worth to you?', valueHint: 'Per month or per year, for you or your department; "nothing" is a useful answer too.',
    contact: 'You may contact me for follow-up questions', send: 'Send', sending: 'Sending…',
    need: 'Please answer at least one question.',
    thanks: 'Thank you! Your feedback has arrived.', thanksBody: 'We will read it carefully. If you left your email and gave permission, we may write to you with a few more questions.',
    other: 'Italiano · English',
  },
} as const;

function initialLang(): Lang {
  const p = new URLSearchParams(window.location.search).get('lang');
  if (p === 'en' || p === 'it') return p;
  return navigator.language?.toLowerCase().startsWith('it') ? 'it' : 'en';
}

function Scale({ value, onChange, label, hint }: { value: number | null; onChange: (v: number | null) => void; label: string; hint: string }) {
  return (
    <div>
      <span className="mb-1 block text-xs text-steel-400">{label}</span>
      <div className="flex gap-1.5" role="radiogroup" aria-label={label}>
        {[1, 2, 3, 4, 5].map((n) => (
          <button key={n} type="button" role="radio" aria-checked={value === n} onClick={() => onChange(value === n ? null : n)}
            className={`h-9 w-9 rounded-md border text-sm ${value === n ? 'border-gold-400 bg-gold-400 text-ink-950' : 'border-ink-600 text-paper hover:border-steel-500'}`}>
            {n}
          </button>
        ))}
      </div>
      <span className="mt-1 block text-[11px] text-steel-500">{hint}</span>
    </div>
  );
}

export function FeedbackPage() {
  const params = new URLSearchParams(window.location.search);
  const [lang, setLang] = useState<Lang>(initialLang);
  const t = T[lang];
  const [f, setF] = useState<FeedbackInput>({
    name: '', email: '', role: 'docente', affiliation: '', subject: (params.get('tema') ?? '').slice(0, 200),
    tried: '', helped: '', wrong: '', missing: '', use_again: '', value: '', usefulness: null, accuracy: null,
    contact_ok: false, lang, source: (params.get('da') ?? '').slice(0, 60), website: '',
  });
  const [state, setState] = useState<'idle' | 'sending' | 'done'>('idle');
  const [error, setError] = useState<string | null>(null);
  const set = <K extends keyof FeedbackInput>(k: K, v: FeedbackInput[K]) => setF((x) => ({ ...x, [k]: v }));
  const answered = [f.tried, f.helped, f.wrong, f.missing, f.value, f.use_again].some((x) => x.trim()) || f.usefulness !== null || f.accuracy !== null;

  async function submit() {
    if (!answered) {
      setError(t.need);
      return;
    }
    setState('sending');
    setError(null);
    try {
      await api.sendFeedback({ ...f, lang });
      setState('done');
    } catch (e) {
      setError((e as Error).message);
      setState('idle');
    }
  }

  return (
    <div className="min-h-screen bg-ink-950 px-4 py-8 text-paper">
      <div className="mx-auto max-w-2xl space-y-5">
        <div className="flex items-start justify-between gap-3">
          <div>
            <div className="text-xs uppercase tracking-widest text-gold-400">NEXUS</div>
            <h1 className="mt-1 text-2xl font-semibold">{t.title}</h1>
          </div>
          <button type="button" className="text-xs text-steel-400 underline" onClick={() => setLang(lang === 'it' ? 'en' : 'it')}>{t.other}</button>
        </div>
        {state === 'done' ? (
          <Card title={t.thanks}><p className="text-sm text-steel-300">{t.thanksBody}</p></Card>
        ) : (
          <form className="space-y-5" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
            <p className="text-sm text-steel-300">{t.intro}</p>
            <Card title={t.subject}>
              <Field label={t.subject} hint={t.subjectHint}>
                <Input value={f.subject} maxLength={200} onChange={(e) => set('subject', e.target.value)} />
              </Field>
            </Card>
            <Card title="">
              <div className="space-y-4">
                <Field label={t.tried}><Textarea value={f.tried} maxLength={4000} onChange={(e) => set('tried', e.target.value)} /></Field>
                <Field label={t.helped}><Textarea value={f.helped} maxLength={4000} onChange={(e) => set('helped', e.target.value)} /></Field>
                <Field label={t.wrong} hint={t.wrongHint}><Textarea value={f.wrong} maxLength={4000} onChange={(e) => set('wrong', e.target.value)} /></Field>
                <Field label={t.missing}><Textarea value={f.missing} maxLength={4000} onChange={(e) => set('missing', e.target.value)} /></Field>
                <div>
                  <span className="mb-1 block text-xs text-steel-400">{t.useAgain}</span>
                  <div className="flex gap-2" role="radiogroup" aria-label={t.useAgain}>
                    {([['si', t.yes], ['forse', t.maybe], ['no', t.no]] as const).map(([v, l]) => (
                      <button key={v} type="button" role="radio" aria-checked={f.use_again === v} onClick={() => set('use_again', f.use_again === v ? '' : v)}
                        className={`rounded-md border px-3 py-1.5 text-sm ${f.use_again === v ? 'border-gold-400 bg-gold-400 text-ink-950' : 'border-ink-600 hover:border-steel-500'}`}>
                        {l}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="grid gap-4 sm:grid-cols-2">
                  <Scale label={t.usefulness} hint={t.scale} value={f.usefulness} onChange={(v) => set('usefulness', v)} />
                  <Scale label={t.accuracy} hint={t.scale} value={f.accuracy} onChange={(v) => set('accuracy', v)} />
                </div>
                <Field label={t.value} hint={t.valueHint}><Input value={f.value} maxLength={300} onChange={(e) => set('value', e.target.value)} /></Field>
              </div>
            </Card>
            <Card title={t.you}>
              <div className="grid gap-3 sm:grid-cols-2">
                <Field label={t.name}><Input value={f.name} maxLength={120} onChange={(e) => set('name', e.target.value)} /></Field>
                <Field label={t.email}><Input type="email" value={f.email} maxLength={200} onChange={(e) => set('email', e.target.value)} /></Field>
                <Field label={t.role}>
                  <Select value={f.role} onChange={(e) => set('role', e.target.value as FeedbackInput['role'])}>
                    {(Object.keys(t.roles) as (keyof typeof t.roles)[]).map((k) => <option key={k} value={k}>{t.roles[k]}</option>)}
                  </Select>
                </Field>
                <Field label={t.affiliation}><Input value={f.affiliation} maxLength={200} onChange={(e) => set('affiliation', e.target.value)} /></Field>
              </div>
              <label className="mt-3 flex items-center gap-2 text-sm text-steel-300">
                <input type="checkbox" checked={f.contact_ok} onChange={(e) => set('contact_ok', e.target.checked)} /> {t.contact}
              </label>
              {/* Campo nascosto contro i bot: una persona non lo vede e lo lascia vuoto. */}
              <input type="text" name="website" tabIndex={-1} autoComplete="off" aria-hidden="true" className="hidden"
                value={f.website} onChange={(e) => set('website', e.target.value)} />
            </Card>
            {error && <p className="text-sm text-bad" role="alert">{error}</p>}
            <Button type="submit" variant="primary" disabled={state === 'sending'}>{state === 'sending' ? t.sending : t.send}</Button>
          </form>
        )}
      </div>
    </div>
  );
}

const USE = { si: 'sì', forse: 'forse', no: 'no', '': '—' } as const;

/** Elenco dei feedback ricevuti, per gli amministratori (Account → Amministrazione). */
export function FeedbackAdmin() {
  const list = useAsync(() => api.feedbackList(), []);
  if (list.loading && !list.data) return <Loading />;
  if (list.error) return <ErrorBox error={list.error} onRetry={list.reload} />;
  const rows: FeedbackItem[] = list.data ?? [];
  return (
    <Card title={`Feedback ricevuti (${rows.length})`}>
      <p className="mb-3 text-xs text-steel-500">
        Modulo pubblico: <a className="underline" href="/feedback" target="_blank" rel="noreferrer">/feedback</a> (si può aggiungere ?da=nome-campagna e ?tema=…).
      </p>
      {rows.length === 0 ? <p className="text-sm text-steel-400">Ancora nessun feedback.</p> : (
        <div className="space-y-3">
          {rows.map((r) => (
            <div key={r.id} className="rounded-md border border-ink-700 p-3 text-sm">
              <div className="flex flex-wrap justify-between gap-2 text-xs text-steel-400">
                <span>{r.name || 'Anonimo'}{r.affiliation ? ` · ${r.affiliation}` : ''} · {r.role}{r.email ? ` · ${r.email}` : ''}{r.contact_ok ? ' · ricontattabile' : ''}</span>
                <span>{new Date(r.created_at).toLocaleString('it-IT')}{r.source ? ` · ${r.source}` : ''}</span>
              </div>
              {r.subject && <div className="mt-1 font-medium">{r.subject}</div>}
              <dl className="mt-2 grid gap-1 text-steel-300">
                {([['Ha provato', r.tried], ['Gli è servito', r.helped], ['Dove ha sbagliato', r.wrong], ['Cosa manca', r.missing], ['Quanto varrebbe', r.value]] as const)
                  .filter(([, v]) => v).map(([k, v]) => <div key={k}><dt className="inline text-steel-500">{k}: </dt><dd className="inline whitespace-pre-wrap">{v}</dd></div>)}
                <div className="text-xs text-steel-400">Lo userebbe di nuovo: {USE[r.use_again]} · utilità {r.usefulness ?? '—'}/5 · affidabilità {r.accuracy ?? '—'}/5</div>
              </dl>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}
