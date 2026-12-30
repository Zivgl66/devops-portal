import type { ReactNode } from "react";
import { Route, Routes } from "react-router";

import { useAuth } from "./auth/AuthContext";
import { MeContext, useMeQuery } from "./auth/useMe";
import { AppShell } from "./components/AppShell";
import { RequireRole } from "./components/RequireRole";
import { Button, Card, FullPage, Spinner } from "./components/ui";
import { ApiError } from "./lib/api";
import type { Role } from "./lib/types";
import { AdminUsersPage } from "./pages/AdminUsersPage";
import { CategoriesPage, ServicesPage } from "./pages/admin/CatalogPages";
import { ConnectorsPage } from "./pages/admin/ConnectorsPage";
import { EmailPage } from "./pages/admin/EmailPage";
import { MemoryPage } from "./pages/admin/MemoryPage";
import { SlaPage } from "./pages/admin/SlaPage";
import { TicketTypeEditorPage } from "./pages/admin/TicketTypeEditor";
import { TicketTypesPage } from "./pages/admin/TicketTypesPage";
import { HomePage } from "./pages/HomePage";
import { NewRequestPage } from "./pages/NewRequestPage";
import { DashboardPage } from "./pages/DashboardPage";
import { DiagnosisPage } from "./pages/DiagnosisPage";
import { NotFoundPage } from "./pages/PlaceholderPages";
import { SettingsPage } from "./pages/SettingsPage";
import { SignInPage } from "./pages/SignInPage";
import { MyTicketsPage, QueuePage } from "./pages/TicketListPage";
import { TicketPage } from "./pages/TicketPage";

export function App() {
  const { signedIn } = useAuth();
  return signedIn ? <SignedInApp /> : <SignInPage />;
}

const only = (role: Role, page: ReactNode) => <RequireRole role={role}>{page}</RequireRole>;

function SignedInApp() {
  const me = useMeQuery();
  const { signOut } = useAuth();

  if (me.isPending) {
    return (
      <FullPage>
        <Spinner label="Signing you in" />
      </FullPage>
    );
  }

  if (me.isError) {
    const expired = me.error instanceof ApiError && me.error.status === 401;
    return (
      <FullPage>
        <Card className="max-w-sm p-6 text-center">
          <h1 className="text-base font-semibold">
            {expired ? "Your session has ended" : "Couldn't load your profile"}
          </h1>
          <p className="mt-1 text-sm text-slate-600">
            {expired ? "Please sign in again." : me.error.message}
          </p>
          <div className="mt-4 flex justify-center gap-2">
            {!expired && (
              <Button variant="secondary" onClick={() => void me.refetch()}>
                Try again
              </Button>
            )}
            <Button onClick={() => void signOut()}>Sign in again</Button>
          </div>
        </Card>
      </FullPage>
    );
  }

  return (
    <MeContext.Provider value={me.data}>
      <Routes>
        <Route element={<AppShell />}>
          <Route index element={<HomePage />} />
          <Route path="tickets" element={<MyTicketsPage />} />
          <Route path="tickets/:key" element={<TicketPage />} />
          <Route path="requests/new" element={<NewRequestPage />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="queue" element={only("contributor", <QueuePage />)} />
          <Route path="dashboard" element={only("contributor", <DashboardPage />)} />
          <Route path="diagnosis" element={only("contributor", <DiagnosisPage />)} />
          <Route path="admin/ticket-types" element={only("admin", <TicketTypesPage />)} />
          <Route path="admin/ticket-types/:id" element={only("admin", <TicketTypeEditorPage />)} />
          <Route path="admin/services" element={only("admin", <ServicesPage />)} />
          <Route path="admin/categories" element={only("admin", <CategoriesPage />)} />
          <Route path="admin/sla" element={only("admin", <SlaPage />)} />
          <Route path="admin/users" element={only("admin", <AdminUsersPage />)} />
          <Route path="admin/connectors" element={only("admin", <ConnectorsPage />)} />
          <Route path="admin/email" element={only("admin", <EmailPage />)} />
          <Route path="admin/memory" element={only("admin", <MemoryPage />)} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>
      </Routes>
    </MeContext.Provider>
  );
}
