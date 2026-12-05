# Project Scope — Project Sentinel

## Objectives
Project Sentinel is an incremental, single-developer platform for application monitoring, incident investigation, and controlled recovery:

1. **Phase 0 (Complete):** Foundation (Sentinel backend, PostgreSQL 16, Alembic baseline, React operations dashboard, Docker Compose).
2. **Phase 1 (Complete):** Independent Demo Shop (`demo-shop/`) with Product & Payment APIs, transactional PostgreSQL checkout, `demo_shop_app` DB role isolation, controlled failure injection (`F001`–`F006`), `/metrics`, `/diagnostics/events`, traffic generator, and `/shop` + `/failure-lab`.
3. **Phase 2 (Complete):** In-app monitoring collector, `metric_samples` history, threshold-based anomaly detection (`D001`–`D006`), incident engine (`incidents`, `incident_events`, `incident_evidence`), and Overview/Metrics/Incidents dashboard pages.
4. **Phase 3:** Adaption AI investigation.
5. **Phase 4:** Approved recovery from a fixed action registry + RecoveryProof.
6. **Phase 5:** Remaining dashboard work.
7. **Phase 6:** End-to-end integration + Google Cloud Run deployment.

## Explicit Scope Restrictions

Project Sentinel intentionally excludes the following:

- **No Kubernetes management**
- **No multi-cloud control**
- **No multi-agent AI**
- **No vector database**
- **No large-data predictive ML**
- **No Prometheus server or Alertmanager** (Sentinel scrapes `/metrics` in-app over HTTP using `prometheus_client`'s text parser; no Prometheus server or Alertmanager is deployed)
- **No arbitrary shell execution**
- **No production infrastructure remediation**
- **Predefined recovery action registry only**
