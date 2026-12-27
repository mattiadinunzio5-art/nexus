import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { mockApi } from './fixtures';
import { renderApp } from './render';

describe('modulo di feedback pubblico', () => {
  it('si apre senza accesso, chiede almeno una risposta e invia le risposte strutturate', async () => {
    const { fetchMock } = mockApi({
      // Nessuna sessione: le altre pagine mostrerebbero il login.
      'GET /api/auth/config': { mode: 'multi', allow_registration: false },
      'GET /api/me': new Response('{}', { status: 401 }),
      'POST /api/feedback': { ok: true, id: 7 },
    });
    window.history.pushState({}, '', '/feedback?da=email-prova&tema=Rapporto%20MSA&lang=it');
    renderApp('/feedback?da=email-prova&tema=Rapporto%20MSA&lang=it');
    expect(await screen.findByRole('heading', { name: 'Come è andata con NEXUS?' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Accedi al tuo account' })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Invia' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Rispondi ad almeno una domanda.');

    await userEvent.type(screen.getByLabelText(/Dove ha sbagliato/), 'Una data sbagliata');
    await userEvent.click(screen.getByRole('radio', { name: 'Sì' }));
    await userEvent.click(screen.getAllByRole('radio', { name: '4' })[0]);
    await userEvent.click(screen.getByRole('button', { name: 'Invia' }));
    expect(await screen.findByText('Grazie! Il tuo feedback è arrivato.')).toBeInTheDocument();

    const call = fetchMock.mock.calls.find(([u, i]) => String(u) === '/api/feedback' && i?.method === 'POST');
    const body = JSON.parse(String(call?.[1]?.body));
    expect(body).toMatchObject({ wrong: 'Una data sbagliata', use_again: 'si', usefulness: 4, accuracy: null,
      subject: 'Rapporto MSA', source: 'email-prova', lang: 'it', website: '' });
  });
});
