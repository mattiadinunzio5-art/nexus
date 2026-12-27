import { Navigate, Route, Routes, useLocation } from 'react-router-dom';
import { FeedbackPage } from './pages/Feedback';
import { AppShell } from './components/layout/AppShell';
import { ActivityPage } from './pages/Activity';
import { BibliographyPage } from './pages/Bibliography';
import { DocumentDetailPage, DocumentsPage } from './pages/Documents';
import { ResearchArchivePage } from './pages/ResearchArchive';
import { DashboardPage } from './pages/Dashboard';
import { ModulePage } from './pages/ModulePage';
import { EventDetailPage, EventsPage } from './pages/History';
import { TimeMachinePage } from './pages/TimeMachine';
import { GraphPage } from './pages/Graph';
import { BriefingPage, ReportEditorPage, StudioPage } from './pages/Studio';
import { LabPage, SimulationPage } from './pages/Lab';
import { LessonDetailPage, LessonsPage } from './pages/Lessons';
import { AnomaliesPage, CausalPage, ConnectionDetailPage, ConnectionsPage, DiscoveryDashboardPage, DiscoverySearchPage, ForesightPage, HypothesesPage, HypothesisDetailPage } from './pages/Discovery';
import { RunDetailPage, WarRoomPage } from './pages/WarRoom';
import { ComparePage, FinancialPage, SeriesDetailPage } from './pages/Financial';
import { NotFoundPage } from './pages/NotFound';
import { NotificationsPage } from './pages/Notifications';
import { ProjectsPage } from './pages/Projects';
import { SearchPage } from './pages/Search';
import { SettingsPage } from './pages/Settings';
import { StartPage } from './pages/Start';
import { DataPolicyPage } from './pages/DataPolicy';
import { SourcesPage } from './pages/Sources';
import { AppStateProvider } from './state/AppState';
import { ScopeProvider } from './state/Scope';
import { AuthProvider } from './state/Auth';
import { AccountPage, AdminPage } from './pages/Account';

export function App() {
  // Modulo di feedback: pagina pubblica, fuori dall'accesso (chi riceve un rapporto per email non ha un account).
  const { pathname } = useLocation();
  if (pathname === '/feedback' || pathname.startsWith('/feedback/')) return <FeedbackPage />;
  return (
    <AuthProvider>
    <AppStateProvider>
    <ScopeProvider>
      <Routes>
        <Route element={<AppShell />}>
          <Route index element={<DashboardPage />} />
          <Route path="start" element={<StartPage />} />
          <Route path="data-policy" element={<DataPolicyPage />} />
          <Route path="modules/:moduleId" element={<ModulePage />} />
          <Route path="projects" element={<ProjectsPage />} />
          <Route path="sources" element={<SourcesPage />} />
          <Route path="activity" element={<ActivityPage />} />
          <Route path="notifications" element={<NotificationsPage />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="search" element={<SearchPage />} />
          <Route path="documents" element={<DocumentsPage />} />
          <Route path="documents/:documentId" element={<DocumentDetailPage />} />
          <Route path="bibliography" element={<BibliographyPage />} />
          <Route path="research" element={<ResearchArchivePage />} />
          <Route path="history" element={<EventsPage />} />
          <Route path="history/events/:eventId" element={<EventDetailPage />} />
          <Route path="time-machine" element={<TimeMachinePage />} />
          <Route path="graph" element={<GraphPage />} />
          <Route path="account" element={<AccountPage />} />
          <Route path="admin" element={<AdminPage />} />
          <Route path="studio" element={<StudioPage />} />
          <Route path="studio/reports/:reportId" element={<ReportEditorPage />} />
          <Route path="briefing" element={<BriefingPage />} />
          <Route path="lessons" element={<LessonsPage />} />
          <Route path="discovery" element={<DiscoveryDashboardPage />} />
          <Route path="discovery/search" element={<DiscoverySearchPage />} />
          <Route path="discovery/connections" element={<ConnectionsPage />} />
          <Route path="discovery/connections/:connectionId" element={<ConnectionDetailPage />} />
          <Route path="discovery/hypotheses" element={<HypothesesPage />} />
          <Route path="discovery/hypotheses/:hypothesisId" element={<HypothesisDetailPage />} />
          <Route path="discovery/anomalies" element={<AnomaliesPage />} />
          <Route path="discovery/causal" element={<CausalPage />} />
          <Route path="discovery/foresight" element={<ForesightPage />} />
          <Route path="discovery/graph" element={<Navigate to="/graph" replace />} />
          <Route path="lessons/:lessonId" element={<LessonDetailPage />} />
          <Route path="lab" element={<LabPage />} />
          <Route path="lab/simulations/:simId" element={<SimulationPage />} />
          <Route path="war-room" element={<WarRoomPage />} />
          <Route path="war-room/runs/:runId" element={<RunDetailPage />} />
          <Route path="financial" element={<FinancialPage />} />
          <Route path="financial/series/:seriesId" element={<SeriesDetailPage />} />
          <Route path="financial/compare" element={<ComparePage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>
      </Routes>
    </ScopeProvider>
    </AppStateProvider>
    </AuthProvider>
  );
}
