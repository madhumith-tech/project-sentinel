# Project Scope — Project Sentinel

## Objectives
Project Sentinel is an incremental, single-developer platform for application monitoring, incident investigation, and controlled recovery:

1. **Phase 0 (Current):** Runnable modular monolith foundation (FastAPI, PostgreSQL 16, Alembic baseline, React operations dashboard, Docker Compose, automated tests, Cloud Run–ready backend Dockerfile).
2. **Phase 1:** Demo Shop (Product API, Payment API, isolated `demo_shop` database) and controlled failure injection (e.g., database latency).
3. **Phase 2:** In-app latency monitoring and threshold-based anomaly detection.
4. **Phase 3:** Incident creation and structured evidence collection.
5. **Phase 4:** Adaption AI-assisted incident investigation.
6. **Phase 5:** Human-approved recovery from a fixed action registry and independent recovery verification.
7. **Phase 6:** Full operations dashboard integration.
8. **Phase 7:** End-to-end integration and Google Cloud Run deployment of the Sentinel backend.

## Explicit Scope Restrictions

Project Sentinel intentionally excludes the following:

- **No Kubernetes management:** Sentinel does not manage Kubernetes clusters, pods, or Helm charts.
- **No multi-cloud control:** Deployment targets local Docker Compose and Google Cloud Run for the Sentinel backend only.
- **No multi-agent AI:** Investigation uses a single scoped AI integration (Adaption AI), not an autonomous multi-agent swarm.
- **No vector database:** No embeddings store or RAG vector database is used.
- **No large-data predictive ML:** No model training pipelines, forecasting models, or big-data ML.
- **No Prometheus or Alertmanager:** Monitoring is strictly in-app latency tracking with threshold-based detection.
- **No arbitrary shell execution:** Neither the backend nor AI components may run arbitrary shell commands.
- **No production infrastructure remediation:** Sentinel never modifies live external production infrastructure.
- **Predefined recovery action registry only:** All future recovery actions must be strictly selected from a predefined, human-approved action registry.
