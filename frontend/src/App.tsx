import { useCallback, useEffect, useState } from "react";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { Header } from "./components/Header";
import { DashboardPage } from "./pages/DashboardPage";
import { FailureLabPage } from "./pages/FailureLabPage";
import { ShopPage } from "./pages/ShopPage";
import { fetchSystemSnapshot } from "./services/healthApi";

interface HeaderMetaState {
  appName: string | null;
  version: string | null;
  environment: string | null;
  isLoading: boolean;
}

export function App() {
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
          <Route path="/shop" element={<ShopPage />} />
          <Route path="/failure-lab" element={<FailureLabPage />} />
        </Routes>
      </div>
    </BrowserRouter>
  );
}

export default App;
