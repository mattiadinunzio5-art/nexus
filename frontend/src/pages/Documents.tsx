import { useScope, scopeKey } from '../state/Scope';
import { ProjectLinkButton } from '../components/ProjectLink';
import { ScopeNote } from '../components/ScopeNote';
import { LicenseBox } from '../components/License';
import { recalledFile, rememberFile, useDraft, useFileDraft, useStickyState } from '../lib/useStickyState';
import { useRef, useState, type FormEvent } from 'react';
import { Link, useParams } from 'react-router-dom';
import { Download, FileUp, Library, Trash2 } from 'lucide-react';
import { DownloadButton } from '../components/ui/DownloadButton';
import { api, ApiError } from '../api/client';
import type { DocumentInfo, DocumentProposals, DocumentTable } from '../api/types';
import { InjectionWarning } from '../components/research';
import { Badge, DemoBadge } from '../components/ui/Badge';
import { Button } from '../components/ui/Button';
import { Card } from '../components/ui/Card';
import { ConfirmDialog } from '../components/ui/ConfirmDialog';
import { Field, Input, Select } from '../components/ui/Form';
import { SearchPicker } from '../components/ui/SearchPicker';
import { PageHeader } from '../components/ui/PageHeader';
import { EmptyState, ErrorBox, Loading } from '../components/ui/States';
import { errorText } from '../lib/forms';
import { formatDateTime } from '../lib/format';
import { useAsync } from '../lib/useAsync';
import { useContextPanel } from '../state/AppState';

const CATEGORY_LABEL = { source_material: 'Materiale di ricerca', user_work: 'Opera personale', dataset: 'Dataset' } as const;

function formatSize(n: number) {
  return n > 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`;
}

function UploadForm({ onDone }: { onDone: () => void }) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [title, setTitle, clearTitle] = useDraft('documents.upload.title', '');
  const [author, setAuthor, clearAuthor] = useDraft('documents.upload.author', '');
  const [category, setCategory, clearCategory] = useDraft<keyof typeof CATEGORY_LABEL>('documents.upload.category', 'source_material');
  const { projectId: activeProject } = useScope();
  // Con un progetto attivo, il caricamento va lì per impostazione predefinita.
  const [projectId, setProjectId] = useStickyState('documents.upload.project', activeProject ? String(activeProject) : '');
  const projects = useAsync(() => api.projects('active'), []);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string }>();
  useFileDraft('documents.upload', fileRef);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const file = fileRef.current?.files?.[0] ?? recalledFile('documents.upload');
    if (!file) return setMsg({ ok: false, text: 'Seleziona un file.' });
    const form = new FormData();
    form.append('file', file);
    if (title.trim()) form.append('title', title.trim());
    form.append('author', author.trim());
    form.append('category', category);
    if (projectId) form.append('project_id', projectId);
    setBusy(true);
    setMsg(undefined);
    try {
      const d = await api.uploadDocument(form);
      setMsg({ ok: true, text: `Importato «${d.title}»: ${d.chunk_count} segmenti indicizzati.` });
      clearTitle();
      clearAuthor();
      clearCategory();
      rememberFile('documents.upload', null);
      if (fileRef.current) fileRef.current.value = '';
      onDone();
    } catch (err) {
      setMsg({ ok: false, text: err instanceof ApiError ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="grid grid-cols-1 gap-3 sm:grid-cols-2">
      <Field label="File (PDF, DOCX, CSV, XLSX, TXT, MD — max 25 MB)" className="sm:col-span-2">
        <input ref={fileRef} type="file" onChange={(e) => rememberFile('documents.upload', e.target.files?.[0])} accept=".pdf,.docx,.csv,.xlsx,.txt,.md" className="block w-full text-sm text-steel-300 file:mr-3 file:rounded-md file:border file:border-ink-600 file:bg-ink-800 file:px-3 file:py-1.5 file:text-paper" />
      </Field>
      <Field label="Titolo (facoltativo)"><Input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={300} /></Field>
      <Field label="Autore (facoltativo)"><Input value={author} onChange={(e) => setAuthor(e.target.value)} maxLength={300} /></Field>
      <Field label="Categoria">
        <Select value={category} onChange={(e) => setCategory(e.target.value as keyof typeof CATEGORY_LABEL)}>
          {Object.entries(CATEGORY_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </Select>
      </Field>
      <Field label="Progetto (facoltativo)">
        <Select value={projectId} onChange={(e) => setProjectId(e.target.value)}>
          <option value="">Nessun progetto</option>
          {(projects.data ?? []).filter((p) => !p.library && (p.my_role ?? 'owner') !== 'viewer').map((p) => <option key={p.id} value={String(p.id)}>{p.title}</option>)}
        </Select>
      </Field>
      <div className="flex items-end justify-end sm:col-span-2">
        <Button type="submit" variant="primary" disabled={busy}><FileUp className="size-4" aria-hidden /> {busy ? 'Importazione…' : 'Importa'}</Button>
      </div>
      {msg && <p role={msg.ok ? 'status' : 'alert'} className={`text-sm sm:col-span-2 ${msg.ok ? 'text-ok' : 'text-bad'}`}>{msg.text}</p>}
    </form>
  );
}

function GutenbergForm({ onDone }: { onDone: () => void }) {
  const [id, setId, clearId] = useDraft('documents.gutenberg.id', '');
  const [title, setTitle, clearTitle] = useDraft('documents.gutenberg.title', '');
  const [author, setAuthor, clearAuthor] = useDraft('documents.gutenberg.author', '');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string }>();
  async function submit(e: FormEvent) {
    e.preventDefault();
    const n = Number(id);
    if (!Number.isInteger(n) || n < 1 || !title.trim()) return setMsg({ ok: false, text: 'Indica ID numerico e titolo.' });
    setBusy(true);
    setMsg(undefined);
    try {
      const d = await api.importGutenberg({ ebook_id: n, title: title.trim(), author: author.trim() });
      setMsg({ ok: true, text: `Importato «${d.title}».` });
      clearId(); clearTitle(); clearAuthor();
      onDone();
    } catch (err) {
      setMsg({ ok: false, text: err instanceof ApiError ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  }
  return (
    <form onSubmit={submit} className="grid grid-cols-1 gap-3 sm:grid-cols-3">
      <Field label="ID ebook" hint="Il numero nell'indirizzo gutenberg.org/ebooks/N"><Input inputMode="numeric" value={id} onChange={(e) => setId(e.target.value)} /></Field>
      <Field label="Titolo"><Input value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
      <Field label="Autore"><Input value={author} onChange={(e) => setAuthor(e.target.value)} /></Field>
      <p className="text-[11px] text-steel-500 sm:col-span-2">Scarica un solo testo su tua richiesta. Lo status di pubblico dominio va verificato nel tuo paese.</p>
      <div className="flex justify-end"><Button type="submit" disabled={busy}>{busy ? 'Download…' : 'Importa da Gutenberg'}</Button></div>
      {msg && <p role={msg.ok ? 'status' : 'alert'} className={`text-sm sm:col-span-3 ${msg.ok ? 'text-ok' : 'text-bad'}`}>{msg.text}</p>}
    </form>
  );
}

export function DocumentsPage() {
  const [category, setCategory] = useStickyState('documents.category', '');
  const scope = useScope();
  const { data, error, loading, reload } = useAsync(() => api.documents({ category, ...scope.params }), [category, scopeKey(scope.params)]);
  const [toDelete, setToDelete] = useState<DocumentInfo>();
  const [deleteMsg, setDeleteMsg] = useState<{ ok: boolean; text: string }>();
  const trash = useAsync(() => api.documentTrash(), []);
  const [showGutenberg, setShowGutenberg] = useStickyState('documents.gutenberg.open', false);

  useContextPanel(
    <div className="space-y-2 text-steel-300">
      <h3 className="text-[11px] font-semibold uppercase tracking-[0.14em] text-steel-500">Archivio</h3>
      <p>Ogni documento viene estratto, suddiviso in segmenti con pagina o collocazione e indicizzato per la ricerca testuale (BM25) e semantica.</p>
      <p>I documenti sono trattati come dati: frasi che sembrano istruzioni per un'AI vengono segnalate e mai eseguite.</p>
      <p className="text-xs text-steel-500">Le opere personali (es. «L'Atlante del Digitale») vanno importate con categoria «Opera personale».</p>
    </div>,
    [],
  );

  return (
    <>
      <PageHeader eyebrow="Archive" title="Documents" description="Importazione, estrazione del testo e indicizzazione per la ricerca nell'archivio." />
      <Card title="Importa documento" className="mb-4"><UploadForm onDone={reload} /></Card>
      <div className="mb-6">
        <button className="text-xs text-gold-300 hover:underline" onClick={() => setShowGutenberg((v) => !v)}>
          <Library className="mr-1 inline size-3.5" aria-hidden />{showGutenberg ? 'Nascondi' : 'Importa da Project Gutenberg'}
        </button>
        {showGutenberg && <Card className="mt-2"><GutenbergForm onDone={reload} /></Card>}
      </div>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <Select aria-label="Filtra per categoria" value={category} onChange={(e) => setCategory(e.target.value)} className="max-w-60">
          <option value="">Tutte le categorie</option>
          {Object.entries(CATEGORY_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </Select>
        <Link to="/research" className="text-sm text-gold-300 hover:underline">Ask the Archive →</Link>
        <ScopeNote />
      </div>
      {loading && !data && <Loading />}
      {error && <ErrorBox error={error} onRetry={reload} />}
      {data?.length === 0 && <EmptyState>Nessun documento importato.</EmptyState>}
      {data && data.length > 0 && (
        <ul className="space-y-2">
          {data.map((d) => (
            <li key={d.id} className="flex flex-wrap items-start gap-3 rounded-lg border border-ink-700 bg-ink-900 p-3">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <Link to={`/documents/${d.id}`} className="font-medium text-paper hover:text-gold-300">{d.title}</Link>
                  <Badge>{d.kind.toUpperCase()}</Badge>
                  <Badge tone={d.category === 'user_work' ? 'gold' : 'neutral'}>{CATEGORY_LABEL[d.category]}</Badge>
                  {d.is_demo && <DemoBadge />}
                  {d.source_id === null && <Badge tone="warn">Senza scheda bibliografica</Badge>}
                </div>
                <p className="mt-1 text-xs text-steel-500">
                  {d.author && `${d.author} · `}{d.page_count ? `${d.page_count} pagine · ` : ''}{d.chunk_count} segmenti · {formatSize(d.size_bytes)} · {formatDateTime(d.created_at)}
                </p>
                {d.flagged_chunks > 0 && <InjectionWarning />}
              </div>
              <DownloadButton path={api.documentFilePath(d.id)} fallbackName={d.filename} className="rounded p-1.5 text-steel-400 hover:bg-ink-800 hover:text-paper" label={`Scarica ${d.title}`}><Download className="size-4" /></DownloadButton>
              <Button variant="ghost" className="px-2 hover:text-bad" onClick={() => setToDelete(d)} aria-label={`Elimina ${d.title}`}><Trash2 className="size-4" /></Button>
            </li>
          ))}
        </ul>
      )}
      <ConfirmDialog
        open={!!toDelete}
        title="Eliminare il documento?"
        message={`«${toDelete?.title ?? ''}» passerà nel cestino: potrai ripristinarlo per 30 giorni, poi sarà eliminato definitivamente.`}
        confirmLabel="Sposta nel cestino"
        onCancel={() => setToDelete(undefined)}
        onConfirm={async () => {
          if (toDelete) {
            try {
              const r = await api.deleteDocument(toDelete.id);
              setDeleteMsg({ ok: true, text: r.recoverable && r.recoverable_until ? `«${toDelete.title}» spostato nel cestino (eliminazione verificata sullo storage). Recuperabile fino al ${formatDateTime(r.recoverable_until)}.` : `«${toDelete.title}» eliminato (il file originale mancava già).` });
            } catch (e) { setDeleteMsg({ ok: false, text: errorText(e) }); }
          }
          setToDelete(undefined);
          await Promise.all([reload(), trash.reload()]);
        }}
      />
      {deleteMsg && <p role={deleteMsg.ok ? 'status' : 'alert'} className={`mt-3 text-sm ${deleteMsg.ok ? 'text-ok' : 'text-bad'}`}>{deleteMsg.text}</p>}
      {trash.data && trash.data.length > 0 && (
        <Card title={`Cestino (${trash.data.length})`} className="mt-6">
          <ul className="space-y-2 text-sm" data-testid="trash">
            {trash.data.map((t) => (
              <li key={t.id} className="flex flex-wrap items-center gap-2">
                <span className="min-w-0 flex-1 text-paper">{t.title} <span className="text-xs text-steel-500">· eliminato {formatDateTime(t.deleted_at)} · {t.recoverable ? `recuperabile fino al ${formatDateTime(t.purge_after)}` : 'file non recuperabile'}</span></span>
                {t.recoverable && <Button className="text-xs" onClick={async () => {
                  try { await api.restoreDocument(t.id); setDeleteMsg({ ok: true, text: `«${t.title}» ripristinato (contenuto verificato).` }); } catch (e) { setDeleteMsg({ ok: false, text: errorText(e) }); }
                  await Promise.all([reload(), trash.reload()]);
                }}>Ripristina</Button>}
              </li>
            ))}
          </ul>
        </Card>
      )}
    </>
  );
}

/** Proposte AI dal documento: nulla si salva finché l'utente non aggiunge la singola voce. */
function ProposalsCard({ doc }: { doc: DocumentInfo }) {
  const [res, setRes] = useState<DocumentProposals>();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string>();
  const [done, setDone] = useState<Record<string, string>>({});
  const key = (k: string, i: number) => `${k}${i}`;
  const mark = (k: string, text: string) => setDone((d) => ({ ...d, [k]: text }));
  async function entityId(name: string): Promise<number | undefined> {
    const found = await api.findEntities({ q: name, origin: 'mine', limit: 20 });
    return found.find((e) => e.name.trim().toLowerCase() === name.trim().toLowerCase())?.id;
  }
  const where = (p: { locator: string; quote: string }) => <p className="mt-1 text-[11px] italic text-steel-500">«{p.quote}»{p.locator ? ` — ${p.locator}` : ''}</p>;
  // Le voci ancora da aggiungere, nell'ordine della pagina (eventi, entità, relazioni): «Aggiungi tutte» le esegue in fila.
  const pending: [string, () => Promise<string>][] = [];
  const [bulk, setBulk] = useState(false);
  async function addAll() {
    setBulk(true); setErr(undefined);
    const errors: string[] = [];
    for (const [k, fn] of pending) {
      try { mark(k, await fn()); } catch (e) { errors.push(e instanceof ApiError ? e.message : String(e)); }
    }
    if (errors.length) setErr(`${errors.length} voci non aggiunte: ${errors[0]}`);
    setBulk(false);
  }
  const action = (k: string, fn: () => Promise<string>) => (
    (!done[k] && pending.push([k, fn])),
    done[k] ? <span className="text-xs text-ok">{done[k]}</span> : (
      <Button className="py-1 text-xs" onClick={async () => { setErr(undefined); try { mark(k, await fn()); } catch (e) { setErr(e instanceof ApiError ? e.message : String(e)); } }}>Aggiungi</Button>
    )
  );
  return (
    <Card title="Proposte dal documento (AI)" className="mb-4">
      <p className="mb-2 text-sm text-steel-300">L'AI legge il documento e propone eventi, entità e relazioni, ciascuno con la frase che lo sostiene. Aggiungi solo quelli che hai controllato.</p>
      <Button disabled={busy} onClick={async () => {
        setBusy(true); setErr(undefined);
        try { setRes(await api.extractFromDocument(doc.id)); setDone({}); } catch (e) { setErr(e instanceof ApiError ? e.message : String(e)); } finally { setBusy(false); }
      }}>{busy ? 'Lettura in corso…' : res ? 'Proponi di nuovo' : 'Proponi eventi ed entità'}</Button>
      {res && (res.events.length + res.entities.length + res.relations.length > 0) && (
        <Button className="ml-2" disabled={bulk} onClick={addAll}>{bulk ? 'Aggiunta in corso…' : 'Aggiungi tutte le proposte'}</Button>
      )}
      {err && <p role="alert" className="mt-2 text-sm text-bad">{err}</p>}
      {res && (
        <div className="mt-3 grid grid-cols-1 gap-4 lg:grid-cols-3">
          <div>
            <h3 className="mb-1 text-[11px] font-semibold uppercase tracking-[0.14em] text-steel-500">Eventi</h3>
            {res.events.length === 0 && <p className="text-xs text-steel-500">Nessuno.</p>}
            <ul className="space-y-2 text-sm">{res.events.map((e, i) => (
              <li key={i} className="border-l border-ink-600 pl-2">
                <p className="text-paper">{e.title} <span className="text-steel-500">({e.start_year}{e.end_year && e.end_year !== e.start_year ? `–${e.end_year}` : ''})</span></p>
                {e.description && <p className="text-xs text-steel-400">{e.description}</p>}
                {where(e)}
                <div className="mt-1">{action(key('e', i), async () => {
                  const ev = await api.createEvent({ title: e.title, start_year: e.start_year, start_month: e.start_month ?? null, start_day: e.start_day ?? null, end_year: e.end_year, countries: e.countries, description: e.description,
                    reliability: 'unverified', reliability_note: `Proposto dall'AI dal documento «${doc.title}»${e.locator ? `, ${e.locator}` : ''}: «${e.quote}»` } as never);
                  if (doc.source_id) await api.linkEventSource(ev.id, doc.source_id, e.locator);
                  return 'Aggiunto all\'archivio storico';
                })}</div>
              </li>
            ))}</ul>
          </div>
          <div>
            <h3 className="mb-1 text-[11px] font-semibold uppercase tracking-[0.14em] text-steel-500">Entità</h3>
            {res.entities.length === 0 && <p className="text-xs text-steel-500">Nessuna.</p>}
            <ul className="space-y-2 text-sm">{res.entities.map((x, i) => (
              <li key={i} className="border-l border-ink-600 pl-2">
                <p className="text-paper">{x.name} <span className="text-[11px] text-steel-500">{x.entity_type}</span></p>
                {where(x)}
                <div className="mt-1">{x.existing_id ? <span className="text-xs text-steel-400">Già nel grafo</span> : action(key('n', i), async () => {
                  await api.createEntity({ name: x.name, entity_type: x.entity_type, description: `Dal documento «${doc.title}»: «${x.quote}»`, document_id: doc.id } as never);
                  return 'Aggiunta al grafo';
                })}</div>
              </li>
            ))}</ul>
          </div>
          <div>
            <h3 className="mb-1 text-[11px] font-semibold uppercase tracking-[0.14em] text-steel-500">Relazioni</h3>
            {res.relations.length === 0 && <p className="text-xs text-steel-500">Nessuna.</p>}
            <ul className="space-y-2 text-sm">{res.relations.map((r, i) => (
              <li key={i} className="border-l border-ink-600 pl-2">
                <p className="text-paper">{r.source} <span className="text-gold-300">→ {r.relation_type} →</span> {r.target}</p>
                {where(r)}
                <div className="mt-1">{action(key('r', i), async () => {
                  const [a, b] = await Promise.all([entityId(r.source), entityId(r.target)]);
                  if (!a || !b) throw new Error(`Aggiungi prima ${!a ? `«${r.source}»` : `«${r.target}»`} (come entità o evento).`);
                  await api.createRelation({ source_entity_id: a, target_entity_id: b, relation_type: r.relation_type,
                    provenance: doc.source_id ? 'sourced' : 'ai_hypothesis', source_id: doc.source_id ?? null,
                    evidence_note: `«${r.quote}»${r.locator ? ` — ${r.locator}` : ''}` });
                  return 'Aggiunta al grafo';
                })}</div>
              </li>
            ))}</ul>
          </div>
          <p className="text-[11px] text-steel-500 lg:col-span-3">{res.note}{!doc.source_id && ' Il documento non ha una scheda bibliografica: le relazioni saranno ipotesi AI da verificare.'}</p>
        </div>
      )}
    </Card>
  );
}

function TablesCard({ doc }: { doc: DocumentInfo }) {
  const [tables, setTables] = useState<DocumentTable[]>();
  const [msg, setMsg] = useState<Record<number, string>>({});
  const [sel, setSel] = useState<Record<number, { column: number; name: string; unit: string }>>({});
  const [err, setErr] = useState<Error>();
  return (
    <Card title="Tabelle di dati nel documento" className="mb-4">
      <p className="mb-2 text-sm text-steel-500">NEXUS cerca righe «data + numeri» (es. «1992-09 806,9»). Una colonna diventa una serie che cita documento e pagina. Confronta i valori con l'originale.</p>
      {!tables && <Button onClick={async () => { try { setTables(await api.documentTables(doc.id)); } catch (e) { setErr(e as Error); } }}>Cerca tabelle</Button>}
      {err && <ErrorBox error={err} />}
      {tables && tables.length === 0 && <EmptyState>Nessuna tabella con date e numeri trovata nel testo.</EmptyState>}
      {tables?.map((t) => {
        const v = sel[t.index] ?? { column: 0, name: '', unit: '' };
        const set = (x: Partial<typeof v>) => setSel({ ...sel, [t.index]: { ...v, ...x } });
        return (
          <div key={t.index} className="mb-3 border-t border-steel-200 pt-2 text-sm">
            <p className="font-medium">{t.page ? `p. ${t.page}` : t.locator || `Tabella ${t.index + 1}`}: {t.rows.length} righe, {t.first} → {t.last}, {t.columns} colonne</p>
            <p className="text-xs text-steel-500">{t.rows.slice(0, 4).map(([d, vals]) => `${d}: ${vals.join(' · ')}`).join(' | ')}{t.rows.length > 4 ? ' …' : ''}</p>
            <div className="mt-1 flex flex-wrap items-end gap-2">
              <Field label="Colonna"><Select value={v.column} onChange={(e) => set({ column: Number(e.target.value) })}>
                {Array.from({ length: t.columns }, (_, i) => <option key={i} value={i}>{i + 1} (es. {t.rows[0][1][i]})</option>)}
              </Select></Field>
              <Field label="Nome della serie"><Input value={v.name} onChange={(e) => set({ name: e.target.value })} /></Field>
              <Field label="Unità"><Input value={v.unit} onChange={(e) => set({ unit: e.target.value })} /></Field>
              <Button disabled={!v.name.trim()} onClick={async () => {
                try {
                  const s = await api.tableToSeries(doc.id, t.index, { ...v, category: 'other' });
                  setMsg({ ...msg, [t.index]: `Serie «${s.name}» creata. ${s.import_warnings.join(' ')}` });
                } catch (e) { setMsg({ ...msg, [t.index]: errorText(e) }); }
              }}>Crea serie</Button>
            </div>
            {msg[t.index] && <p className="mt-1 text-xs">{msg[t.index]}</p>}
          </div>
        );
      })}
    </Card>
  );
}

export function DocumentDetailPage() {
  const id = Number(useParams().documentId);
  const doc = useAsync(() => api.document(id), [id]);
  const [offset, setOffset] = useState(0);
  const chunks = useAsync(() => api.chunks(id, offset, 30), [id, offset]);
  const [saveError, setSaveError] = useState<Error>();

  if (doc.loading && !doc.data) return <Loading />;
  if (doc.error) return <ErrorBox error={doc.error} onRetry={doc.reload} />;
  const d = doc.data!;
  return (
    <>
      <PageHeader eyebrow="Documento" title={d.title} description={`${d.filename} · ${d.kind.toUpperCase()} · ${d.chunk_count} segmenti`}
        actions={<ProjectLinkButton type="document" id={d.id} />} />
      <Card title="Collegamento bibliografico" className="mb-4">
        <div className="flex flex-wrap items-end gap-3">
          <Field label="Scheda bibliografica" className="min-w-60 flex-1">
            <SearchPicker
              kind="source" ariaLabel="Scheda bibliografica"
              value={d.source_id ? String(d.source_id) : ''}
              placeholder="Nessuna (le citazioni useranno solo titolo e autore): cerca una scheda…"
              onChange={async (v) => {
                setSaveError(undefined);
                try {
                  doc.setData(await api.updateDocument(d.id, { source_id: v ? Number(v) : null }));
                } catch (err) {
                  setSaveError(err as Error);
                }
              }}
            />
          </Field>
          <Link to="/bibliography" className="text-xs text-gold-300 hover:underline">Gestisci bibliografia</Link>
        </div>
        {d.license_note && <p className="mt-3 text-xs text-steel-500">Licenza: {d.license_note}</p>}
        <LicenseBox ids={[d.license_id]} />
        {saveError && <div className="mt-2"><ErrorBox error={saveError} /></div>}
      </Card>
      {!d.library && <ProposalsCard doc={d} />}
      {!d.library && <TablesCard doc={d} />}
      <Card title="Testo estratto">
        {chunks.loading && <Loading />}
        {chunks.error && <ErrorBox error={chunks.error} />}
        <ol className="space-y-3">
          {chunks.data?.map((c) => (
            <li key={c.id} className="border-l border-ink-600 pl-3">
              <p className="text-[11px] text-steel-500">#{c.ordinal + 1} · {c.locator || '—'} {c.injection_flag && <InjectionWarning />}</p>
              <p className="whitespace-pre-line text-sm text-steel-300">{c.text}</p>
            </li>
          ))}
        </ol>
        <div className="mt-4 flex justify-between">
          <Button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 30))}>Precedenti</Button>
          <Button disabled={(chunks.data?.length ?? 0) < 30} onClick={() => setOffset(offset + 30)}>Successivi</Button>
        </div>
      </Card>
    </>
  );
}
