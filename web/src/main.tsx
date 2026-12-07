import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router";

import { App } from "./App";
import { AuthProvider } from "./auth/AuthContext";
import { type AuthBackend, createAuthBackend } from "./auth/backends";
import { Button, Card, FullPage } from "./components/ui";
import { loadAuthConfig } from "./lib/api";
import "./styles.css";

const root = createRoot(document.getElementById("root")!);
const queryClient = new QueryClient({
  defaultOptions: { queries: { refetchOnWindowFocus: false } },
});

async function bootstrap() {
  let backend: AuthBackend;
  try {
    backend = await createAuthBackend(await loadAuthConfig());
  } catch (err) {
    root.render(<StartupError message={err instanceof Error ? err.message : String(err)} />);
    return;
  }

  root.render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <AuthProvider backend={backend}>
          <BrowserRouter>
            <App />
          </BrowserRouter>
        </AuthProvider>
      </QueryClientProvider>
    </StrictMode>,
  );
}

function StartupError({ message }: { message: string }) {
  return (
    <FullPage>
      <Card className="max-w-sm p-6 text-center">
        <h1 className="text-base font-semibold">The portal can't start</h1>
        <p className="mt-1 text-sm text-slate-600">
          The API didn't answer. It may be restarting.
        </p>
        <p className="mt-2 font-mono text-xs break-words text-slate-400">{message}</p>
        <Button className="mt-4" onClick={() => window.location.reload()}>
          Retry
        </Button>
      </Card>
    </FullPage>
  );
}

void bootstrap();
