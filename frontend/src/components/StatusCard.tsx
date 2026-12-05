import type { ComponentHealth } from "../types/health";

interface StatusCardProps {
  title: string;
  state: ComponentHealth;
  badgeText: string;
  primaryValue: string;
  detail: string;
}

const STATE_CLASS_MAP: Record<ComponentHealth, string> = {
  healthy: "status-healthy",
  unavailable: "status-unavailable",
  unknown: "status-unknown",
  loading: "status-loading",
};

export function StatusCard({
  title,
  state,
  badgeText,
  primaryValue,
  detail,
}: StatusCardProps) {
  return (
    <article className="status-card" aria-label={title}>
      <div className="status-card-top">
        <h2 className="status-card-title">{title}</h2>
        <span className={`status-badge ${STATE_CLASS_MAP[state]}`}>
          <span className="status-dot" aria-hidden="true" />
          {badgeText}
        </span>
      </div>
      <div className="status-card-value">{primaryValue}</div>
      <p className="status-card-detail">{detail}</p>
    </article>
  );
}
