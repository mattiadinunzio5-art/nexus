import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { mockApi } from './fixtures';
import { renderApp } from './render';

const conn = {
  id: 4, session_id: 1, kind: 'shared_actors', kind_label: 'Attori condivisi', title: 'Fine di Bretton Woods ↔ Crisi del dollaro',
  elements: [{ type: 'event', id: 1, label: 'Fine di Bretton Woods' }, { type: 'event', id: 2, label: 'Crisi del dollaro' }], period: '1971–1973',
  evidence: [{ kind: 'actors', label: 'Attori comuni', detail: 'Federal Reserve' }], sources: [3], reliability: 'medium',
  reliability_reasons: ['1 fonti, 1 indipendenti'], explanation: 'Gli stessi attori compaiono in entrambi gli eventi.',
  caveats: ['La connessione non dimostra un rapporto di causa-effetto: va verificata.'], score: 3, status: 'new', graph_relation_id: null, created_at: '2026-11-07T10:00:00Z',
};
const hyp = {
  id: 9, session_id: 1, connection_id: 4, title: 'Bretton Woods e crisi del dollaro sono collegati', description: 'Ipotesi.\n\nNon è una scoperta dimostrata.',
  phenomena: ['Fine di Bretton Woods', 'Crisi del dollaro'], motivation: 'Connessione', supporting: ['Attori comuni: Federal Reserve'], contrary: ['Fonte unica'],
  missing: ['Una fonte esplicita'], method: ['Cercare passaggi nei documenti'], confidence: 'low', status: 'verifying', archived: false,
  verification: [{ at: '2026-11-07T10:00:00Z', suggested: 'inconclusive', checks: [{ check: 'Passaggi nei documenti', outcome: 'nothing_found', detail: 'Nessun passaggio.' }] }],
  decision_note: '', decided_at: null, origin: 'rules', graph_entity_id: null, created_at: '2026-11-07T10:00:00Z',
};

describe('discovery intelligence', () => {
  it('shows the NEXUS Library results separately, read-only', async () => {
    const libConn = { ...conn, id: 40, title: 'Panic of 1907 — Inflazione USA', library: true };
    const { calls } = mockApi({
      'GET /api/notifications': [],
      'GET /api/discovery/connections': (url: string) => (url.includes('origin=library') ? [libConn] : []),
      'GET /api/discovery/connections/40': libConn,
    });
    renderApp('/discovery/connections');
    expect(await screen.findByText(/Nessuna connessione con questi filtri/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Biblioteca NEXUS' }));
    expect(await screen.findByText('Panic of 1907 — Inflazione USA')).toBeInTheDocument();
    expect(screen.getByText(/in sola lettura/)).toBeInTheDocument();
    expect(calls.some((c) => c.url.includes('/api/discovery/connections?origin=library'))).toBe(true);
    await userEvent.click(screen.getByText('Panic of 1907 — Inflazione USA'));
    expect(await screen.findByText('Federal Reserve')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Accetta/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Genera l'ipotesi/ })).not.toBeInTheDocument();
  });

  it('dashboard warns honestly when the archive is empty and starts an autonomous session', async () => {
    const { calls } = mockApi({
      'GET /api/notifications': [],
      'GET /api/discovery/overview': {
        connections: 0, connections_new: 0, hypotheses: 0, hypotheses_by_status: { to_verify: 0, verifying: 0, confirmed: 0, rejected: 0, inconclusive: 0 },
        anomalies_open: 0, running: [], latest_connections: [], latest_hypotheses: [], latest_anomalies: [], archive: { events: 0, series: 0, entities: 0 },
      },
      'POST /api/discovery/sessions': { id: 5, mode: 'autonomous', status: 'queued' },
      'GET /api/discovery/sessions/5': {
        id: 5, mode: 'autonomous', query: '', status: 'completed', cursor: 7, steps_total: 7, plan: ['Esame delle conoscenze disponibili'], scope: {},
        steps: [{ ordinal: 1, step: 'survey', label: 'Esame delle conoscenze disponibili', status: 'executed', executor: 'local', summary: 'Archivio: 0 eventi', counts: {}, error: null, duration_ms: 3, model: '' }],
        result: { synthesis: { text: 'L’archivio non contiene ancora abbastanza materiale.', executor: 'local', references: [] }, leads: [] },
        limits: { max_seconds: 120, max_items: 60, max_llm_calls: 0, provider: 'none' }, llm_calls: 0, elapsed_ms: 10, error: null, created_at: '2026-11-07T10:00:00Z',
      },
      'GET /api/discovery/sessions': [{ id: 5, mode: 'autonomous', query: '', status: 'completed', created_at: '2026-11-07T10:00:00Z' }],
    });
    renderApp('/discovery');
    expect(await screen.findByText(/L'archivio è vuoto/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Discovery autonoma/ }));
    expect(await screen.findByText(/non contiene ancora abbastanza materiale/)).toBeInTheDocument();
    expect(calls.find((c) => c.method === 'POST' && c.url === '/api/discovery/sessions')?.body).toEqual({ mode: 'autonomous', query: '' });
    expect(screen.getByText(/AI non configurata: sintesi locale/)).toBeInTheDocument();
  });

  it('Analizza starts a guided session in the active project and opens that result', async () => {
    localStorage.setItem('nexus.scope', JSON.stringify({ projectId: 17, projectTitle: 'Shock petroliferi', mode: 'project' }));
    const query = 'Relazione tra inflazione e PIL, Italia 1973–1982';
    const session = {
      id: 5, mode: 'guided', query, status: 'completed', cursor: 6, steps_total: 6,
      plan: ['Comprensione della domanda'], steps: [], scope: {},
      result: { synthesis: { text: 'Risultato della sessione richiesta.', executor: 'local', references: [] }, leads: [] },
      limits: { max_seconds: 120, max_items: 60, max_llm_calls: 0, provider: 'none' }, llm_calls: 0, elapsed_ms: 10, error: null,
      created_at: '2026-11-07T10:00:00Z',
    };
    const { calls } = mockApi({
      'GET /api/notifications': [],
      'GET /api/discovery/overview': { connections: 0, connections_new: 0, hypotheses: 0, hypotheses_by_status: {}, anomalies_open: 0,
        running: [], latest_connections: [], latest_hypotheses: [], latest_anomalies: [], archive: { events: 0, series: 0, entities: 0 } },
      'POST /api/discovery/sessions': session,
      'GET /api/discovery/sessions/5': session,
      'GET /api/discovery/sessions': [session],
    });
    renderApp('/discovery');
    await userEvent.type(await screen.findByRole('textbox', { name: 'Domanda di discovery' }), query);
    await userEvent.click(screen.getByRole('button', { name: 'Analizza' }));
    expect(await screen.findByText('Risultato della sessione richiesta.')).toBeInTheDocument();
    expect(calls.find((c) => c.method === 'POST' && c.url === '/api/discovery/sessions')?.body)
      .toEqual({ mode: 'guided', query, project_id: 17 });
    expect(calls.some((c) => c.url.includes('/api/discovery/overview?project_id=17'))).toBe(true);
    localStorage.removeItem('nexus.scope');
  });

  it('connection detail shows evidence and caveats and saves to the graph only as a hypothesis', async () => {
    const { calls } = mockApi({
      'GET /api/notifications': [],
      'GET /api/discovery/connections/4': conn,
      'POST /api/discovery/connections/4/status': { ...conn, status: 'accepted', graph_relation_id: 12 },
    });
    renderApp('/discovery/connections/4');
    expect(await screen.findByText('Federal Reserve')).toBeInTheDocument();
    expect(screen.getByText(/non dimostra un rapporto di causa-effetto/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Accetta/ }));
    expect(await screen.findByText(/come ipotesi \(non come relazione documentata\)/)).toBeInTheDocument();
    expect(calls.find((c) => c.url.endsWith('/status'))?.body).toEqual({ status: 'accepted' });
  });

  it('hypothesis decision requires the user and shows the verification checks', async () => {
    const { calls } = mockApi({
      'GET /api/notifications': [],
      'GET /api/discovery/hypotheses/9': hyp,
      'POST /api/discovery/hypotheses/9/decision': { ...hyp, status: 'inconclusive', decision_note: 'Mancano fonti', decided_at: '2026-11-07T11:00:00Z' },
    });
    renderApp('/discovery/hypotheses/9');
    expect(await screen.findByText('Nessun passaggio.')).toBeInTheDocument();
    expect(screen.getByText(/solo un suggerimento/)).toBeInTheDocument();
    const card = screen.getByRole('heading', { name: /Esito \(deciso da te\)/ }).closest('section')!;
    await userEvent.type(within(card).getByLabelText(/Motivazione/), 'Mancano fonti');
    await userEvent.click(within(card).getByRole('button', { name: 'Registra' }));
    expect(await screen.findByText('Esito registrato.')).toBeInTheDocument();
    expect(calls.find((c) => c.url.endsWith('/decision'))?.body).toEqual({ status: 'inconclusive', note: 'Mancano fonti' });
  });

  it('shows what the hypothesis proves, blocks confirmation on correlation alone and lets the user edit it', async () => {
    const corr = { ...hyp, evidence_level: { level: 'correlation', label: 'Correlazione', explanation: 'Due serie si muovono insieme.', basis: 'correlation', basis_label: 'Correlazione' }, can_confirm: false };
    const { calls } = mockApi({
      'GET /api/notifications': [],
      'GET /api/discovery/hypotheses/9': corr,
      'PATCH /api/discovery/hypotheses/9': { ...corr, title: 'Ipotesi riformulata', status: 'to_verify', verification: [...corr.verification, { at: '2026-11-08T10:00:00Z', checks: [], suggested: 'to_verify', edited: ['title'] }] },
    });
    renderApp('/discovery/hypotheses/9');
    expect(await screen.findByTestId('evidence-level')).toHaveTextContent('Correlazione: Due serie si muovono insieme.');
    expect(screen.getByRole('option', { name: /Confermata \(non ancora possibile\)/ })).toBeDisabled();
    expect(screen.getByTestId('confirm-rule')).toHaveTextContent('da sola non basta');
    await userEvent.click(screen.getByRole('button', { name: /Modifica titolo/ }));
    const title = screen.getByLabelText('Titolo');
    await userEvent.clear(title);
    await userEvent.type(title, 'Ipotesi riformulata');
    await userEvent.click(screen.getByRole('button', { name: 'Salva modifiche' }));
    expect(await screen.findByText(/Ultima modifica: title/)).toBeInTheDocument();
    expect((calls.find((c) => c.method === 'PATCH')?.body as { title: string }).title).toBe('Ipotesi riformulata');
    // la verifica precedente resta visibile anche dopo la modifica
    expect(screen.getByText(/solo un suggerimento/)).toBeInTheDocument();
  });

  it('is reachable from the main navigation', async () => {
    mockApi({ 'GET /api/notifications': [], 'GET /api/discovery/overview': new Response('{}', { status: 500 }) });
    renderApp('/discovery/anomalies');
    expect((await screen.findAllByRole('link', { name: /Discovery Intelligence/ }))[0]).toHaveAttribute('href', '/discovery');
  });
});
