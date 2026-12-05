# Project Scope — Project Sentinel

## Objectives
Project Sentinel is an incremental, single-developer platform for application monitoring, incident investigation, and controlled recovery:

1. **Phase 0 (Complete):** Runnable modular monolith foundation for Sentinel (`backend/`, `frontend/`, PostgreSQL 16, Alembic baseline, Docker Compose).
2. **Phase 1 (Complete):** Independent Demo Shop (`demo-shop/`) with Product & Payment APIs, transactional PostgreSQL checkout, isolated `demo_shop_app` DB role, controlled failure injection (`F001`–`F006`), Prometheus `/metrics`, symptom-only diagnostic events, bounded traffic generator, and `/shop` + `/failure-lab` UI pages.
3. **Phase 2:** In-app latency monitoring and threshold-based anomaly detection.
4. **Phase 3:** Incident creation and structured evidence collection.
5. **Phase 4:** Adaption AI-assisted incident investigation.
6. **Phase 5:** Human-approved recovery from a fixed action registry and independent recovery verification.
7. **Phase 6:** Operations dashboard expansion.
8. **Phase 7:** End-to-end integration and Google Cloud Run deployment of the Sentinel backend.

## Explicit Scope Restrictions

Project Sentinel intentionally excludes the following:

- **No Kubernetes management**
- **No multi-cloud control**
- **No multi-agent AI**
- **No vector database**
- **No large-data predictive ML**
- **No Prometheus server or Alertmanager** (Demo Shop exposes `/metrics` in Prometheus text format for Sentinel's in-app Phase 2 polling/monitoring; no Prometheus server or Alertmanager is deployed)
- **No arbitrary shell execution**
- **No production infrastructure remediation**
- **Predefined recovery action registry only**
