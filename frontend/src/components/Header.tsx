import { NavLink } from "react-router-dom";

interface HeaderProps {
  appName: string | null;
  version: string | null;
  environment: string | null;
  isLoading: boolean;
}

export function Header({
  appName,
  version,
  environment,
  isLoading,
}: HeaderProps) {
  return (
    <header className="app-header">
      <div className="header-inner">
        <div className="brand-group">
          <div className="brand-mark" aria-hidden="true">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none">
              <path
                d="M12 2L4 5.5V11.5C4 16.8 7.4 21.6 12 23C16.6 21.6 20 16.8 20 11.5V5.5L12 2Z"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinejoin="round"
              />
              <path
                d="M7.5 12.5H10L11.5 9.5L13.5 15L15 12.5H16.5"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </div>
          <div>
            <h1 className="brand-title">{appName ?? "Project Sentinel"}</h1>
            <p className="brand-subtitle">Operations &amp; Readiness Console</p>
          </div>
        </div>

        <nav className="app-nav" aria-label="Primary Navigation">
          <NavLink
            to="/"
            end
            className={({ isActive }) =>
              `nav-link ${isActive ? "nav-link-active" : ""}`
            }
          >
            Overview
          </NavLink>
          <NavLink
            to="/metrics"
            className={({ isActive }) =>
              `nav-link ${isActive ? "nav-link-active" : ""}`
            }
          >
            Metrics
          </NavLink>
          <NavLink
            to="/incidents"
            className={({ isActive }) =>
              `nav-link ${isActive ? "nav-link-active" : ""}`
            }
          >
            Incidents
          </NavLink>
          <NavLink
            to="/intelligence"
            className={({ isActive }) =>
              `nav-link ${isActive ? "nav-link-active" : ""}`
            }
          >
            Intelligence
          </NavLink>
          <NavLink
            to="/shop"
            className={({ isActive }) =>
              `nav-link ${isActive ? "nav-link-active" : ""}`
            }
          >
            Demo Shop
          </NavLink>
          <NavLink
            to="/failure-lab"
            className={({ isActive }) =>
              `nav-link ${isActive ? "nav-link-active" : ""}`
            }
          >
            Failure Lab
          </NavLink>
        </nav>

        <div className="header-meta">
          <span className="meta-pill">
            Version:{" "}
            <strong>
              {version ? `v${version}` : isLoading ? "loading..." : "unavailable"}
            </strong>
          </span>
          <span className="meta-pill">
            Environment:{" "}
            <strong>
              {environment ?? (isLoading ? "loading..." : "unknown")}
            </strong>
          </span>
        </div>
      </div>
    </header>
  );
}
