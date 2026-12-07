import { useScope } from '../state/Scope';
import { ProjectWorkspace } from '../components/ProjectWorkspace';
import { useEffect, useState, type FormEvent } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Archive, ArchiveRestore, MessageSquare, Pencil, Plus, Share2, Trash2 } from 'lucide-react';
import { useAuth } from '../state/Auth';
import { Badge } from '../components/ui/Badge';
import { Input, Select } from '../components/ui/Form';
import { errorText } from '../lib/forms';
import { api, ApiError } from '../api/client';
import type { Project, ProjectInput, ProjectStatus } from '../api/types';
import { DemoBadge } from '../components/ui/Badge';
import { Button } from '../components/ui/Button';
import { Card } from '../components/ui/Card';
import { ConfirmDialog } from '../components/ui/ConfirmDialog';
import { PageHeader } from '../components/ui/PageHeader';
import { EmptyState, ErrorBox, Loading } from '../components/ui/States';
import { formatDateTime } from '../lib/format';
import { useAsync } from '../lib/useAsync';
import { useDraft, useStickyState } from '../lib/useStickyState';
import { useContextPanel } from '../state/AppState';

const inputCls =
  'w-full rounded-md border border-ink-700 bg-ink-950 px-3 py-2 text-sm text-paper placeholder:text-steel-500 focus:border-gold-500 focus:outline-none';

export function ProjectForm({
  initial,
  submitLabel,
  onSubmit,
  onCancel,
  draftKey = 'project.new',
}: {
  draftKey?: string;
  initial?: Pick<Project, 'title' | 'description'> & ProjectInput;
  submitLabel: string;
  onSubmit: (data: { title: string; description: string } & ProjectInput) => Promise<void>;
  onCancel?: () => void;
}) {
  const [title, setTitle, clearTitle] = useDraft(`${draftKey}.title`, initial?.title ?? '');
  const [description, setDescription, clearDescription] = useDraft(`${draftKey}.description`, initial?.description ?? '');
  const [question, setQuestion, clearQuestion] = useDraft(`${draftKey}.question`, initial?.research_question ?? '');
  const [objectives, setObjectives, clearObjectives] = useDraft(`${draftKey}.objectives`, initial?.objectives ?? '');
  const [hypotheses, setHypotheses, clearHypotheses] = useDraft(`${draftKey}.hypotheses`, initial?.hypotheses ?? '');
  const [scope, setScope, clearScope] = useDraft(`${draftKey}.scope`, initial?.scope ?? '');
  const [from, setFrom, clearFrom] = useDraft(`${draftKey}.from`, initial?.period_start != null ? String(initial.period_start) : '');
  const [to, setTo, clearTo] = useDraft(`${draftKey}.to`, initial?.period_end != null ? String(initial.period_end) : '');
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const clearAll = () => [clearTitle, clearDescription, clearQuestion, clearObjectives, clearHypotheses, clearScope, clearFrom, clearTo].forEach((f) => f());

  /** Solo i campi del disegno di ricerca cambiati (alla creazione: quelli compilati). */
  function design(): ProjectInput | string {
    const out: ProjectInput = {};
    const year = (v: string) => (v.trim() === '' ? null : Number(v));
    const ys = year(from), ye = year(to);
    if ((ys !== null && !Number.isInteger(ys)) || (ye !== null && !Number.isInteger(ye))) return 'Gli anni del periodo devono essere numeri interi.';
    if (ys !== null && ye !== null && ye < ys) return "L'anno finale del periodo precede quello iniziale.";
    const text: [keyof ProjectInput, string, string | undefined][] = [
      ['research_question', question.trim(), initial?.research_question], ['objectives', objectives.trim(), initial?.objectives], ['hypotheses', hypotheses.trim(), initial?.hypotheses], ['scope', scope.trim(), initial?.scope],
    ];
    for (const [k, v, old] of text) if (v !== (old ?? '')) (out as Record<string, unknown>)[k] = v;
    if (ys !== (initial?.period_start ?? null)) out.period_start = ys;
    if (ye !== (initial?.period_end ?? null)) out.period_end = ye;
    return out;
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    const t = title.trim();
    if (!t) return setError('Il titolo è obbligatorio.');
    if (t.length > 200) return setError('Il titolo non può superare 200 caratteri.');
    if (description.length > 5000) return setError('La descrizione non può superare 5000 caratteri.');
    const extra = design();
    if (typeof extra === 'string') return setError(extra);
    setBusy(true);
    setError(undefined);
    try {
      await onSubmit({ title: t, description: description.trim(), ...extra });
      clearAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} noValidate className="space-y-3">
      <label className="block">
        <span className="mb-1 block text-xs text-steel-400">Titolo</span>
        <input className={inputCls} value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} placeholder="Es. Il sistema di Bretton Woods" />
      </label>
      <label className="block">
        <span className="mb-1 block text-xs text-steel-400">Descrizione (facoltativa)</span>
        <textarea className={`${inputCls} min-h-20`} value={description} onChange={(e) => setDescription(e.target.value)} maxLength={5000} />
      </label>
      <fieldset className="space-y-3 rounded-md border border-ink-700 p-3">
        <legend className="px-1 text-xs text-steel-400">Disegno della ricerca (facoltativo, consigliato per una tesi)</legend>
        <label className="block">
          <span className="mb-1 block text-xs text-steel-400">Domanda di ricerca</span>
          <textarea className={`${inputCls} min-h-16`} value={question} onChange={(e) => setQuestion(e.target.value)} maxLength={2000}
            placeholder="Es. Come è cambiata la produzione di plastica tra il 1950 e il 2025, e con quali effetti?" />
        </label>
        <label className="block">
          <span className="mb-1 block text-xs text-steel-400">Obiettivi (uno per riga)</span>
          <textarea className={`${inputCls} min-h-16`} value={objectives} onChange={(e) => setObjectives(e.target.value)} maxLength={5000} />
        </label>
        <label className="block">
          <span className="mb-1 block text-xs text-steel-400">Ipotesi di lavoro (una per riga)</span>
          <textarea className={`${inputCls} min-h-16`} value={hypotheses} onChange={(e) => setHypotheses(e.target.value)} maxLength={5000}
            placeholder="Es. La crescita della produzione ha preceduto di decenni le politiche sui rifiuti." />
        </label>
        <div className="grid gap-3 sm:grid-cols-[8rem_8rem_1fr]">
          <label className="block">
            <span className="mb-1 block text-xs text-steel-400">Periodo: dal</span>
            <input className={inputCls} inputMode="numeric" value={from} onChange={(e) => setFrom(e.target.value)} placeholder="1950" />
          </label>
          <label className="block">
            <span className="mb-1 block text-xs text-steel-400">Periodo: al</span>
            <input className={inputCls} inputMode="numeric" value={to} onChange={(e) => setTo(e.target.value)} placeholder="2025" />
          </label>
          <label className="block">
            <span className="mb-1 block text-xs text-steel-400">Perimetro (paesi, settori, fonti)</span>
            <input className={inputCls} value={scope} onChange={(e) => setScope(e.target.value)} maxLength={2000} placeholder="Es. mondo, UE; produzione e rifiuti" />
          </label>
        </div>
      </fieldset>
      {error && <p role="alert" className="text-sm text-bad">{error}</p>}
      <div className="flex justify-end gap-2">
        {onCancel && <Button onClick={() => { clearAll(); onCancel(); }} disabled={busy}>Annulla</Button>}
        <Button type="submit" variant="primary" disabled={busy}>{submitLabel}</Button>
      </div>
    </form>
  );
}

function ProjectDesign({ p }: { p: Project }) {
  const period = p.period_start != null || p.period_end != null ? `${p.period_start ?? '…'}–${p.period_end ?? '…'}` : '';
  if (!p.research_question && !p.objectives && !p.hypotheses && !p.scope && !period) return null;
  return (
    <dl className="mt-2 grid gap-x-3 gap-y-1 rounded-md border border-ink-800 bg-ink-950/60 p-3 text-sm sm:grid-cols-[9rem_1fr]">
      {p.research_question && <><dt className="text-xs text-steel-500">Domanda di ricerca</dt><dd className="text-paper">{p.research_question}</dd></>}
      {p.objectives && (
        <><dt className="text-xs text-steel-500">Obiettivi</dt>
          <dd><ul className="list-disc pl-4 text-steel-300">{p.objectives.split('\n').filter((x) => x.trim()).map((o, i) => <li key={i}>{o.replace(/^[-•*]\s*/, '')}</li>)}</ul></dd></>
      )}
      {p.hypotheses && (
        <><dt className="text-xs text-steel-500">Ipotesi</dt>
          <dd><ul className="list-disc pl-4 text-steel-300">{p.hypotheses.split('\n').filter((x) => x.trim()).map((o, i) => <li key={i}>{o.replace(/^[-•*]\s*/, '')}</li>)}</ul></dd></>
      )}
      {period && <><dt className="text-xs text-steel-500">Periodo</dt><dd className="text-steel-300">{period}</dd></>}
      {p.scope && <><dt className="text-xs text-steel-500">Perimetro</dt><dd className="text-steel-300">{p.scope}</dd></>}
    </dl>
  );
}

/** Estrae e aggiunge le proposte AI da tutti i documenti del progetto, uno alla volta, con l'avanzamento. */
function ExtractAll({ projectId }: { projectId: number }) {
  const [log, setLog] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  async function go() {
    setBusy(true); setLog([]);
    const docs = await api.projectItems(projectId, 'document');
    for (const [i, d] of docs.entries()) {
      setLog((l) => [...l, `${i + 1}/${docs.length} «${d.label}»: lettura…`]);
      try {
        const r = await api.extractFromDocument(d.id, true);
        const a = r.applied?.added;
        setLog((l) => [...l.slice(0, -1), `${i + 1}/${docs.length} «${d.label}»: ${a ? `${a.events} eventi, ${a.entities} entità, ${a.relations} relazioni aggiunte` : 'fatto'}`]);
      } catch (e) {
        setLog((l) => [...l.slice(0, -1), `${i + 1}/${docs.length} «${d.label}»: ${e instanceof ApiError ? e.message : String(e)}`]);
      }
    }
    setBusy(false);
  }
  return (
    <div className="mt-2 text-sm">
      <Button className="py-1 text-xs" disabled={busy} onClick={go}>{busy ? 'Estrazione in corso…' : 'Estrai eventi ed entità da tutti i documenti'}</Button>
      <p className="mt-1 text-[11px] text-steel-500">Gli eventi entrano «da verificare», con la frase del documento che li sostiene.</p>
      {log.length > 0 && <ul className="mt-1 space-y-0.5 text-xs text-steel-300">{log.map((x, i) => <li key={i}>{x}</li>)}</ul>}
    </div>
  );
}

function SharePanel({ projectId }: { projectId: number }) {
  const members = useAsync(() => api.members(projectId), [projectId]);
  const [email, setEmail] = useDraft(`project.${projectId}.shareEmail`, '');
  const [role, setRole] = useState('viewer');
  const [confirming, setConfirming] = useState(false);
  const [err, setErr] = useState<string>();
  return (
    <div className="mt-3 rounded-md border border-ink-700 p-3" data-testid="share-panel">
      <ul className="mb-2 space-y-1 text-sm">
        {members.data?.map((m) => (
          <li key={m.user_id} className="flex items-center gap-2 text-steel-300">
            <span className="min-w-0 flex-1 truncate">{m.display_name} · {m.email}</span><Badge>{m.role}</Badge>
            {m.role !== 'owner' && <button className="text-[11px] text-steel-500 hover:text-bad" onClick={async () => { await api.removeMember(projectId, m.user_id); await members.reload(); }}>rimuovi</button>}
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap gap-2">
        <Input aria-label="Email da invitare" placeholder="email@esempio.org" className="min-w-48 flex-1" value={email} onChange={(e) => setEmail(e.target.value)} />
        <Select aria-label="Ruolo" className="w-auto" value={role} onChange={(e) => setRole(e.target.value)}><option value="viewer">Lettura</option><option value="editor">Modifica</option></Select>
        <Button disabled={!email.trim()} onClick={() => setConfirming(true)}>Condividi</Button>
      </div>
      {err && <p role="alert" className="mt-2 text-sm text-bad">{err}</p>}
      <ConfirmDialog open={confirming} title="Condividere il progetto?" message={`${email} potrà ${role === 'editor' ? 'leggere e modificare' : 'leggere'} rapporti e appunti di questo progetto. I documenti dell'archivio restano privati.`}
        confirmLabel="Condividi" onCancel={() => setConfirming(false)}
        onConfirm={async () => { setConfirming(false); setErr(undefined); try { await api.addMember(projectId, email.trim(), role); setEmail(''); await members.reload(); } catch (e) { setErr(errorText(e)); } }} />
    </div>
  );
}

function CollabPanel({ projectId }: { projectId: number }) {
  const comments = useAsync(() => api.comments(projectId), [projectId]);
  const history = useAsync(() => api.projectHistory(projectId), [projectId]);
  const [body, setBody] = useDraft(`project.${projectId}.comment`, '');
  const [err, setErr] = useState<string>();
  const [tab, setTab] = useState<'comments' | 'history'>('comments');

  async function send(e: FormEvent) {
    e.preventDefault();
    setErr(undefined);
    try {
      await api.addComment(projectId, body);
      setBody('');
      await Promise.all([comments.reload(), history.reload()]);
    } catch (x) {
      setErr(errorText(x));
    }
  }

  return (
    <div className="mt-3 rounded-md border border-ink-700 p-3" data-testid="collab-panel">
      <div className="mb-3 flex gap-1" role="tablist">
        {([['comments', 'Commenti'], ['history', 'Cronologia']] as const).map(([k, v]) => (
          <button key={k} type="button" role="tab" aria-selected={tab === k} onClick={() => setTab(k)}
            className={`rounded-md px-3 py-1 text-sm ${tab === k ? 'bg-ink-800 text-paper' : 'text-steel-400 hover:text-paper'}`}>{v}</button>
        ))}
      </div>
      {tab === 'comments' ? (
        <>
          {comments.error && <ErrorBox error={comments.error} onRetry={comments.reload} />}
          {comments.data?.length === 0 && <p className="mb-2 text-sm text-steel-400">Nessun commento. Chi ha accesso al progetto, anche in sola lettura, può commentare.</p>}
          <ul className="mb-3 space-y-2">
            {comments.data?.map((c) => (
              <li key={c.id} className="rounded-md bg-ink-950 p-2 text-sm">
                <div className="mb-1 flex items-center gap-2 text-[11px] text-steel-500">
                  <span className="font-medium text-steel-300">{c.author?.display_name ?? 'Utente rimosso'}</span>
                  <span>{formatDateTime(c.created_at)}</span>
                  <button className="ml-auto hover:text-bad" onClick={async () => { setErr(undefined); try { await api.deleteComment(projectId, c.id); await comments.reload(); } catch (x) { setErr(errorText(x)); } }}>elimina</button>
                </div>
                <p className="whitespace-pre-line text-steel-200">{c.body}</p>
              </li>
            ))}
          </ul>
          <form onSubmit={send} className="flex flex-wrap gap-2">
            <textarea aria-label="Nuovo commento" rows={2} maxLength={5000} className={`${inputCls} min-w-48 flex-1`} placeholder="Scrivi un commento…" value={body} onChange={(e) => setBody(e.target.value)} />
            <Button type="submit" disabled={!body.trim()}>Invia</Button>
          </form>
        </>
      ) : (
        <>
          {history.error && <ErrorBox error={history.error} onRetry={history.reload} />}
          {history.data?.length === 0 && <p className="text-sm text-steel-400">Nessuna modifica registrata.</p>}
          <ol className="space-y-1 text-sm">
            {history.data?.map((h) => (
              <li key={h.id} className="flex flex-wrap gap-x-2 text-steel-300">
                <span className="text-[11px] text-steel-500">{formatDateTime(h.created_at)}</span>
                <span className="text-[11px] text-steel-400">{h.user ?? (h.actor === 'ai' ? 'AI' : 'Sistema')}</span>
                <span className="min-w-0 basis-full sm:basis-auto">{h.summary}</span>
              </li>
            ))}
          </ol>
        </>
      )}
      {err && <p role="alert" className="mt-2 text-sm text-bad">{err}</p>}
    </div>
  );
}

export function ProjectsPage() {
  const { mode } = useAuth();
  const [sharing, setSharing] = useState<number>();
  const [discussing, setDiscussing] = useState<number>();
  const [opened, setOpened] = useState<number>();
  const scope = useScope();
  const [params, setParams] = useSearchParams();
  const [filter, setFilter] = useState<ProjectStatus>('active');
  const [creatingSticky, setCreating] = useStickyState('projects.creating', false);
  const creating = creatingSticky || params.get('new') === '1';
  const [editingId, setEditingId] = useStickyState<number | undefined>('projects.editing', undefined);
  const [toDelete, setToDelete] = useState<Project>();
  const [deleting, setDeleting] = useState(false);
  const [actionError, setActionError] = useState<Error>();
  const highlight = Number(params.get('id')) || undefined;
  const { data, error, loading, reload } = useAsync(() => api.projects(filter), [filter]);

  useContextPanel(
    <div className="space-y-2 text-steel-300">
      <h3 className="text-[11px] font-semibold uppercase tracking-[0.14em] text-steel-500">Projects</h3>
      <p>I progetti raccoglieranno documenti, fonti, appunti e rapporti man mano che i moduli verranno sviluppati.</p>
      <p className="text-xs text-steel-500">L'eliminazione è irreversibile e richiede sempre una conferma esplicita. Ogni operazione è registrata.</p>
    </div>,
    [],
  );

  useEffect(() => {
    if (highlight) document.getElementById(`project-${highlight}`)?.scrollIntoView({ block: 'center' });
  }, [highlight, data]);

  async function run(fn: () => Promise<unknown>) {
    setActionError(undefined);
    try {
      await fn();
      await reload();
    } catch (e) {
      setActionError(e as Error);
    }
  }

  return (
    <>
      <PageHeader
        eyebrow="Workspace"
        title="Projects"
        actions={!creating && (
          <Button variant="primary" onClick={() => setCreating(true)}>
            <Plus className="size-4" aria-hidden /> Nuovo progetto
          </Button>
        )}
      />
      {creating && (
        <Card title="Nuovo progetto" className="mb-6">
          <ProjectForm
            submitLabel="Crea progetto"
            onCancel={() => {
              setCreating(false);
              params.delete('new');
              setParams(params, { replace: true });
            }}
            onSubmit={async (d) => {
              await api.createProject(d);
              setCreating(false);
              setFilter('active');
              await reload();
            }}
          />
        </Card>
      )}
      <div className="mb-4 flex gap-1" role="tablist" aria-label="Filtro stato">
        {(['active', 'archived'] as const).map((s) => (
          <button
            key={s}
            role="tab"
            aria-selected={filter === s}
            onClick={() => setFilter(s)}
            className={`rounded-md px-3 py-1.5 text-sm ${filter === s ? 'bg-ink-800 text-paper' : 'text-steel-400 hover:text-paper'}`}
          >
            {s === 'active' ? 'Attivi' : 'Archiviati'}
          </button>
        ))}
      </div>
      {actionError && <div className="mb-4"><ErrorBox error={actionError} /></div>}
      {loading && !data && <Loading />}
      {error && <ErrorBox error={error} onRetry={reload} />}
      {data && data.length === 0 && (
        <EmptyState>{filter === 'active' ? 'Nessun progetto attivo. Crea il primo progetto.' : 'Nessun progetto archiviato.'}</EmptyState>
      )}
      {data && data.length > 0 && (
        <ul className="space-y-3">
          {data.map((p) => (
            <li
              key={p.id}
              id={`project-${p.id}`}
              className={`rounded-lg border bg-ink-900 p-4 ${highlight === p.id ? 'border-gold-500/70' : 'border-ink-700'}`}
            >
              {editingId === p.id ? (
                <ProjectForm
                  initial={p}
                  draftKey={`project.${p.id}.edit`}
                  submitLabel="Salva"
                  onCancel={() => setEditingId(undefined)}
                  onSubmit={async (d) => {
                    await api.updateProject(p.id, d);
                    setEditingId(undefined);
                    await reload();
                  }}
                />
              ) : (
                <div className="flex flex-wrap items-start gap-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="min-w-0 break-words font-medium text-paper">{p.title}</h2>
                      {p.is_demo && <DemoBadge />}
                      {p.my_role && p.my_role !== 'owner' && <Badge tone="gold">Condiviso con te · {p.my_role === 'editor' ? 'modifica' : 'lettura'}</Badge>}
                    </div>
                    {p.description && <p className="mt-1 whitespace-pre-line text-sm text-steel-400">{p.description}</p>}
                    <ProjectDesign p={p} />
                    <ExtractAll projectId={p.id} />
                    <p className="mt-2 text-[11px] text-steel-500">
                      Creato {formatDateTime(p.created_at)} · Aggiornato {formatDateTime(p.updated_at)}
                    </p>
                  </div>
                  <div className="flex shrink-0 gap-1">
                    {mode !== 'local' && (p.my_role ?? 'owner') === 'owner' && (
                      <Button variant="ghost" className="px-2" onClick={() => setSharing(sharing === p.id ? undefined : p.id)} aria-label={`Condividi ${p.title}`}><Share2 className="size-4" /></Button>
                    )}
                    <Button variant={scope.projectId === p.id ? 'primary' : 'ghost'} className="text-xs" aria-pressed={scope.projectId === p.id}
                      onClick={() => scope.setProject(scope.projectId === p.id ? null : p.id, p.title)}>
                      {scope.projectId === p.id ? 'Progetto attivo' : 'Lavora su questo progetto'}
                    </Button>
                    <Button variant="ghost" className="text-xs" aria-expanded={opened === p.id} onClick={() => setOpened(opened === p.id ? undefined : p.id)}>
                      {opened === p.id ? 'Chiudi panoramica' : 'Panoramica'}
                    </Button>
                    <Button variant="ghost" className="px-2" onClick={() => setDiscussing(discussing === p.id ? undefined : p.id)} aria-label={`Commenti e cronologia di ${p.title}`} aria-expanded={discussing === p.id}>
                      <MessageSquare className="size-4" />
                    </Button>
                    <Button variant="ghost" className="px-2" onClick={() => setEditingId(p.id)} aria-label={`Modifica ${p.title}`}>
                      <Pencil className="size-4" />
                    </Button>
                    {p.status === 'active' ? (
                      <Button variant="ghost" className="px-2" onClick={() => run(() => api.updateProject(p.id, { status: 'archived' }))} aria-label={`Archivia ${p.title}`}>
                        <Archive className="size-4" />
                      </Button>
                    ) : (
                      <Button variant="ghost" className="px-2" onClick={() => run(() => api.updateProject(p.id, { status: 'active' }))} aria-label={`Ripristina ${p.title}`}>
                        <ArchiveRestore className="size-4" />
                      </Button>
                    )}
                    <Button variant="ghost" className="px-2 hover:text-bad" onClick={() => setToDelete(p)} aria-label={`Elimina ${p.title}`}>
                      <Trash2 className="size-4" />
                    </Button>
                  </div>
                  {sharing === p.id && <div className="basis-full"><SharePanel projectId={p.id} /></div>}
                  {discussing === p.id && <div className="basis-full"><CollabPanel projectId={p.id} /></div>}
                  {opened === p.id && <div className="basis-full"><ProjectWorkspace projectId={p.id} canEdit={(p.my_role ?? 'owner') !== 'viewer'} /></div>}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      <ConfirmDialog
        open={!!toDelete}
        title="Eliminare il progetto?"
        message={`«${toDelete?.title ?? ''}» verrà eliminato definitivamente. L'operazione non è reversibile. In alternativa puoi archiviarlo.`}
        confirmLabel="Elimina definitivamente"
        busy={deleting}
        onCancel={() => setToDelete(undefined)}
        onConfirm={async () => {
          if (!toDelete) return;
          setDeleting(true);
          await run(() => api.deleteProject(toDelete.id));
          setDeleting(false);
          setToDelete(undefined);
        }}
      />
    </>
  );
}
