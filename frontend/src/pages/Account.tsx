import { FeedbackAdmin } from './Feedback';
import { useState } from 'react';
import { api } from '../api/client';
import { Badge } from '../components/ui/Badge';
import { Button } from '../components/ui/Button';
import { Card } from '../components/ui/Card';
import { Field, Input, Select } from '../components/ui/Form';
import { PageHeader } from '../components/ui/PageHeader';
import { ErrorBox, Loading } from '../components/ui/States';
import { formatDateTime } from '../lib/format';
import { errorText } from '../lib/forms';
import { useAsync } from '../lib/useAsync';
import { useAuth } from '../state/Auth';

const LIMIT_LABEL: Record<string, [string, string]> = {
  projects: ['Progetti', 'max_projects'], documents: ['Documenti', 'max_documents'], storage_mb: ['Spazio (MB)', 'max_storage_mb'],
  series: ['Serie', 'max_series'], ai_runs_today: ['Ricerche AI (24 ore)', 'ai_runs_per_day'],
};

export function AccountPage() {
  const { user, mode, refresh, logout, siteUrl } = useAuth();
  const usage = useAsync(() => api.usage(), []);
  const plans = useAsync(() => api.plans(), []);
  const sessions = useAsync(() => (mode === 'multi' ? api.sessions() : Promise.resolve([])), [mode]);
  const [name, setName] = useState(user?.display_name ?? '');
  const [pw, setPw] = useState({ current: '', next: '' });
  const [msg, setMsg] = useState<{ ok: boolean; text: string }>();
  const act = async (fn: () => Promise<unknown>, ok: string) => { setMsg(undefined); try { await fn(); setMsg({ ok: true, text: ok }); } catch (e) { setMsg({ ok: false, text: errorText(e) }); } };

  return (
    <>
      <PageHeader eyebrow="System" title="Account" description={mode === 'local' ? 'Modalità locale personale: utente unico sul tuo computer, nessun limite.' : 'Profilo, sicurezza, piano e utilizzo.'}
        actions={mode !== 'local' && <Button onClick={logout}>Esci</Button>} />
      {msg && <p role={msg.ok ? 'status' : 'alert'} className={`mb-3 text-sm ${msg.ok ? 'text-ok' : 'text-bad'}`}>{msg.text}</p>}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card title="Profilo">
          <p className="mb-3 text-sm text-steel-300">{user?.email} · <Badge>{user?.role}</Badge> <Badge tone="gold">{user?.plan}</Badge></p>
          <div className="flex items-end gap-2">
            <Field label="Nome visualizzato" className="flex-1"><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
            <Button disabled={!name.trim()} onClick={() => act(async () => { await api.updateProfile(name.trim()); await refresh(); }, 'Profilo aggiornato.')}>Salva</Button>
          </div>
        </Card>
        <Card title="Piano e utilizzo">
          {usage.loading && <Loading />}
          {usage.error && <ErrorBox error={usage.error} />}
          {usage.data && (
            <>
              <p className="mb-2 text-sm text-paper">{usage.data.plan.name} <span className="text-xs text-steel-500">· {usage.data.plan.price_note}</span></p>
              <ul className="space-y-1 text-sm">
                {Object.entries(LIMIT_LABEL).map(([k, [label, lk]]) => {
                  const limit = usage.data!.plan[lk as keyof typeof usage.data.plan] as number | null;
                  return <li key={k} className="flex justify-between gap-2 text-steel-300"><span>{label}</span><span className="text-paper">{usage.data!.usage[k]} / {limit ?? 'illimitato'}</span></li>;
                })}
              </ul>
            </>
          )}
          {plans.data && <p className="mt-3 text-xs text-steel-500">{plans.data.note}</p>}
        </Card>
        {mode !== 'local' && <AssistantToken />}
        {mode === 'supabase' && (
          <Card title="Password e account">
            <p className="text-sm text-steel-300">Il tuo account è lo stesso del sito NEXUS: password e recupero si gestiscono lì.</p>
            {siteUrl && <a className="mt-2 inline-block text-sm text-gold-300 hover:underline" href={`${siteUrl.replace(/\/+$/, '')}/forgot-password`}>Cambia o recupera la password</a>}
          </Card>
        )}
        {mode === 'multi' && (
          <>
            <Card title="Cambia password">
              <div className="space-y-2">
                <Field label="Password attuale"><Input type="password" autoComplete="current-password" value={pw.current} onChange={(e) => setPw({ ...pw, current: e.target.value })} /></Field>
                <Field label="Nuova password" hint="Le altre sessioni verranno chiuse."><Input type="password" autoComplete="new-password" value={pw.next} onChange={(e) => setPw({ ...pw, next: e.target.value })} /></Field>
                <Button onClick={() => act(async () => { await api.changePassword(pw.current, pw.next); setPw({ current: '', next: '' }); await sessions.reload(); }, 'Password modificata.')}>Aggiorna password</Button>
              </div>
            </Card>
            <Card title="Sessioni attive">
              <ul className="divide-y divide-ink-700 text-sm">
                {sessions.data?.map((s) => (
                  <li key={s.id} className="flex flex-wrap items-center gap-2 py-2">
                    <span className="min-w-0 flex-1 truncate text-steel-300">{s.user_agent || 'Dispositivo sconosciuto'} · {s.ip}</span>
                    <span className="text-[11px] text-steel-500">{formatDateTime(s.last_seen_at ?? s.created_at)}</span>
                    {s.current ? <Badge tone="ok">Questa sessione</Badge> : <Button variant="ghost" className="text-xs" onClick={() => act(async () => { await api.revokeSession(s.id); await sessions.reload(); }, 'Sessione chiusa.')}>Chiudi</Button>}
                  </li>
                ))}
              </ul>
            </Card>
          </>
        )}
      </div>
    </>
  );
}

/** Token per l'assistente: accesso di 30 giorni, revocabile, mostrato una sola volta. */
function AssistantToken() {
  const st = useAsync(() => api.assistantToken(), []);
  const [token, setToken] = useState<string>();
  const [err, setErr] = useState<string>();
  const [copied, setCopied] = useState(false);
  const run = async (fn: () => Promise<void>) => { setErr(undefined); try { await fn(); await st.reload(); } catch (e) { setErr(errorText(e)); } };
  return (
    <Card title="Token per l'assistente">
      <p className="mb-3 text-sm text-steel-300">
        Permette a un assistente (per esempio Claude) di lavorare sul tuo account. Vale 30 giorni, si può revocare in ogni momento
        e un nuovo token sostituisce il precedente. Non condividerlo con nessun altro.
      </p>
      {st.data?.active
        ? <p className="mb-3 text-sm text-paper"><Badge tone="ok">Attivo</Badge> scade il {formatDateTime(st.data.expires_at!)}{st.data.last_seen_at ? ` · ultimo uso ${formatDateTime(st.data.last_seen_at)}` : ''}</p>
        : st.data && <p className="mb-3 text-sm text-steel-400">Nessun token attivo.</p>}
      {token && (
        <div className="mb-3 space-y-2" data-testid="assistant-token">
          <p className="text-sm text-gold-300">Copialo ora: non verrà più mostrato.</p>
          <Input readOnly aria-label="Token per l'assistente" value={token} onFocus={(e) => e.currentTarget.select()} />
          <Button className="text-xs" onClick={async () => { try { await navigator.clipboard.writeText(token); setCopied(true); } catch { setCopied(false); } }}>{copied ? 'Copiato' : 'Copia'}</Button>
        </div>
      )}
      <div className="flex flex-wrap gap-2">
        <Button variant="primary" onClick={() => run(async () => { const r = await api.createAssistantToken(); setCopied(false); setToken(r.token); })}>{st.data?.active ? 'Crea un nuovo token' : 'Crea'}</Button>
        {st.data?.active && <Button variant="ghost" className="hover:text-bad" onClick={() => run(async () => { await api.revokeAssistantToken(); setToken(undefined); })}>Revoca</Button>}
      </div>
      {err && <p role="alert" className="mt-2 text-sm text-bad">{err}</p>}
    </Card>
  );
}

/** Integrità dei file: database ↔ storage, file orfani, cestino scaduto. */
function StorageHealth() {
  const last = useAsync(() => api.storageCheck(), []);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string>();
  const c = last.data?.last;
  const r = c?.result;
  const n = (x?: unknown[]) => x?.length ?? 0;
  return (
    <div className="mb-4 rounded-lg border border-ink-700 bg-ink-900 p-3 text-sm" data-testid="storage-health">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-paper">Integrità dei file</span>
        {c && <Badge tone={c.status === 'ok' ? 'ok' : 'warn'}>{c.status === 'ok' ? 'Nessun problema' : c.status === 'problems' ? `${r?.problems ?? 0} problemi` : 'Controllo non riuscito'}</Badge>}
        <span className="text-xs text-steel-500">{c ? `ultimo controllo ${formatDateTime(c.started_at)} (${c.trigger})` : 'mai eseguito'}</span>
        <span className="flex-1" />
        <Button className="text-xs" disabled={busy} onClick={async () => { setBusy(true); try { await api.runStorageCheck(); await last.reload(); } finally { setBusy(false); } }}>Controlla ora</Button>
        {c && (n(r?.orphan_files) > 0 || n(r?.expired_trash) > 0) && <Button className="text-xs" disabled={busy} onClick={async () => {
          setBusy(true);
          try { const o = await api.storageCleanup(); setMsg(`Rimossi ${o.removed_orphans.length} file orfani e ${o.purged_trash.length} elementi scaduti del cestino.`); await api.runStorageCheck(); await last.reload(); } finally { setBusy(false); }
        }}>Rimuovi orfani e cestino scaduto</Button>}
      </div>
      {r && !r.error && <p className="mt-1 text-xs text-steel-400">{r.documents} documenti · {r.files} file · {r.trash_items} nel cestino · documenti senza file: {n(r.missing_files)} · file orfani: {n(r.orphan_files)} · dimensioni diverse: {n(r.size_mismatch)} · contenuto alterato: {n(r.hash_mismatch)} (su {r.hash_checked} verificati con SHA-256) · cestino scaduto: {n(r.expired_trash)}</p>}
      {r?.error && <p className="mt-1 text-xs text-bad">{r.error}</p>}
      {msg && <p role="status" className="mt-1 text-xs text-ok">{msg}</p>}
    </div>
  );
}

export function AdminPage() {
  const users = useAsync(() => api.adminUsers(), []);
  const stats = useAsync(() => api.adminStats(), []);
  const [err, setErr] = useState<string>();
  const update = async (id: number, data: Record<string, unknown>) => { setErr(undefined); try { await api.adminUpdateUser(id, data); await users.reload(); } catch (e) { setErr(errorText(e)); } };
  return (
    <>
      <PageHeader eyebrow="System" title="Administration" description="Utenti, ruoli, piani e stato degli account. Nessun pagamento reale: i piani si assegnano qui." />
      {stats.data && <p className="mb-4 text-sm text-steel-300">{Object.entries(stats.data).filter(([, v]) => typeof v === 'number').map(([k, v]) => `${k}: ${v}`).join(' · ')}</p>}
      {err && <div className="mb-3"><ErrorBox error={new Error(err)} /></div>}
      {users.loading && !users.data && <Loading />}
      {users.error && <ErrorBox error={users.error} />}
      <StorageHealth />
      {users.data && (
        <div className="overflow-x-auto rounded-lg border border-ink-700">
          <table className="w-full min-w-[760px] text-left text-sm">
            <thead className="bg-ink-900 text-[11px] uppercase tracking-wider text-steel-500"><tr><th className="px-3 py-2">Utente</th><th className="px-3 py-2">Ruolo</th><th className="px-3 py-2">Piano</th><th className="px-3 py-2">Utilizzo</th><th className="px-3 py-2">Stato</th></tr></thead>
            <tbody className="divide-y divide-ink-700">
              {users.data.map((u) => (
                <tr key={u.id}>
                  <td className="px-3 py-2"><span className="text-paper">{u.display_name}</span><span className="block text-xs text-steel-500">{u.email} · ultimo accesso {formatDateTime(u.last_login_at)}</span></td>
                  <td className="px-3 py-2">{u.is_local ? u.role : <Select aria-label={`Ruolo di ${u.email}`} className="w-auto py-1" value={u.role} onChange={(e) => update(u.id, { role: e.target.value })}><option value="user">user</option><option value="admin">admin</option></Select>}</td>
                  <td className="px-3 py-2">{u.is_local ? u.plan : <Select aria-label={`Piano di ${u.email}`} className="w-auto py-1" value={u.plan} onChange={(e) => update(u.id, { plan: e.target.value })}><option value="free">free</option><option value="premium">premium</option></Select>}</td>
                  <td className="px-3 py-2 text-xs text-steel-400">{u.usage.projects} progetti · {u.usage.documents} documenti · {u.usage.storage_mb} MB</td>
                  <td className="px-3 py-2">{u.is_local ? <Badge>locale</Badge> : <Button variant="ghost" className="text-xs" onClick={() => update(u.id, { is_active: !u.is_active })}>{u.is_active ? 'Disattiva' : 'Riattiva'}</Button>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="mt-6"><FeedbackAdmin /></div>
    </>
  );
}
