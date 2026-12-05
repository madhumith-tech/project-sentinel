import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useCallback, useEffect, useState } from "react";
import { BrowserRouter, Link, Route, Routes } from "react-router-dom";
import { Header } from "./components/Header";
import { DashboardPage } from "./pages/DashboardPage";
import { DemoModePage } from "./pages/DemoModePage";
import { FailureLabPage } from "./pages/FailureLabPage";
import { IncidentDetailPage } from "./pages/IncidentDetailPage";
import { IncidentsPage } from "./pages/IncidentsPage";
import { IntelligencePage } from "./pages/IntelligencePage";
import { MetricsPage } from "./pages/MetricsPage";
import { ShopPage } from "./pages/ShopPage";
import { fetchSystemSnapshot } from "./services/healthApi";

interface HeaderMetaState {
  appName: string | null;
  version: string | null;
  environment: string | null;
  isLoading: boolean;
}

export function createAppQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: 1,
        refetchOnWindowFocus: false,
        refetchIntervalInBackground: false,
      },
    },
  });
}

const defaultQueryClient = createAppQueryClient();

export function App({ queryClient = defaultQueryClient }: { queryClient?: QueryClient }) {
  const [headerMeta, setHeaderMeta] = useState<HeaderMetaState>({
    appName: null,
    version: null,
    environment: null,
    isLoading: true,
  });

  const handleMetaUpdate = useCallback((meta: HeaderMetaState) => {
    setHeaderMeta(meta);
  }, []);

  useEffect(() => {
    let mounted = true;
    void fetchSystemSnapshot().then((snapshot) => {
      if (!mounted) {
        return;
      }
      setHeaderMeta({
        appName: snapshot.appName,
        version: snapshot.version,
        environment: snapshot.environment,
        isLoading: false,
      });
    });
    return () => {
      mounted = false;
    };
  }, []);

  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <div className="app-shell">
          <Header
            appName={headerMeta.appName}
            version={headerMeta.version}
            environment={headerMeta.environment}
            isLoading={headerMeta.isLoading}
          />
          <Routes>
            <Route
              path="/"
              element={<DashboardPage onHeaderMetaUpdate={handleMetaUpdate} />}
            />
            <Route path="/metrics" element={<MetricsPage />} />
            <Route path="/incidents" element={<IncidentsPage />} />
            <Route path="/incidents/:id" element={<IncidentDetailPage />} />
            <Route path="/intelligence" element={<IntelligencePage />} />
            <Route path="/shop" element={<ShopPage />} />
            <Route path="/failure-lab" element={<FailureLabPage />} />
            <Route path="/demo" element={<DemoModePage />} />
            <Route
              path="*"
              element={
                <main className="dashboard-main">
                  <div className="empty-panel">
                    <strong>Page Not Found</strong> — The requested route does not
                    exist in Project Sentinel.{" "}
                    <Link to="/">Return to Overview</Link>
                  </div>
                </main>
              }
            />
          </Routes>
        </div>
      </BrowserRouter>
    </QueryClientProvider>
  );
}

export default App;
