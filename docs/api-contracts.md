# API Contracts — Phase 0

Base URL (local): `http://localhost:8000`

All responses are JSON. Unhandled errors return HTTP 500 with `{"status": "error", "detail": "Internal server error."}` and never expose stack traces or credentials.

---

## 1. Service Metadata
`GET /`

Returns basic service identification, version, and active environment.

### Success Response — `200 OK`
```json
{
  "name": "Project Sentinel",
  "description": "AI-powered application monitoring, incident investigation, and controlled recovery platform.",
  "version": "0.1.0",
  "environment": "development"
}
```

---

## 2. Process Liveness
`GET /api/v1/health/live`

Checks that the FastAPI process is running and responsive. Does **not** touch PostgreSQL.

### Success Response — `200 OK`
```json
{
  "status": "ok",
  "service": "Project Sentinel",
  "version": "0.1.0",
  "environment": "development",
  "timestamp": "2026-12-05T11:00:00.000000Z"
}
```

---

## 3. Database-Backed Readiness
`GET /api/v1/health/ready`

Executes a live `SELECT 1` query against PostgreSQL and reports the measured query duration in milliseconds.

### Success Response — `200 OK`
```json
{
  "status": "ready",
  "database": {
    "status": "healthy",
    "duration_ms": 2.15
  },
  "timestamp": "2026-12-05T11:00:00.000000Z"
}
```

### Failure Response (Database Unavailable) — `503 Service Unavailable`
```json
{
  "status": "unavailable",
  "detail": "Database is unavailable.",
  "database": {
    "status": "unavailable",
    "duration_ms": 3001.42
  },
  "timestamp": "2026-12-05T11:00:00.000000Z"
}
```
