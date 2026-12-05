# Architecture — Project Sentinel

## Logical Independence (Sentinel vs Demo Shop)

Sentinel (`backend/`) and Demo Shop (`demo-shop/`) are **strictly independent** FastAPI services sharing one PostgreSQL 16 instance with isolated databases and roles:

```
+---------------------------------------+
|   React Operations UI (port 5173)     |
|   /  Dashboard   /shop   /failure-lab |
+----------+------------------+---------+
           |                  |
     HTTP  |                  | HTTP
           v                  v
+--------------------+   +-----------------------------------+
| Sentinel Backend   |   | Demo Shop Backend (port 8001)     |
| (port 8000)        |   | --workers 1 (in-memory faults)    |
| User: sentinel_user|   | User: demo_shop_app               |
+---------+----------+   +-----------------+-----------------+
          |                                |
          v                                v
+--------------------+   +-----------------------------------+
| DB: sentinel       |   | DB: demo_shop                     |
| (CONNECT revoked   |   | products, inventory, orders,      |
|  from PUBLIC)      |   | order_items, payments             |
+--------------------+   +-----------------------------------+
```

- **Code isolation:** `backend/` never imports `demo-shop/` and `demo-shop/` never imports `backend/`.
- **Database isolation:** `database/init/01-init-databases.sh` revokes `CONNECT` on `sentinel` from `PUBLIC` and creates `demo_shop_app` owning only `demo_shop`. Demo Shop settings contain no Sentinel database URL.
- **Single-worker design:** `demo-shop` runs strictly with `--workers 1` because `FaultEngine` state and the `DiagnosticsEventBuffer` (500-event ring buffer) live in process memory. Multiple workers would split fault state across processes.
- **Telemetry boundary:** Demo Shop exposes `/metrics` (`prometheus_client`) and `/api/v1/diagnostics/events` (symptom-only messages), containing no monitoring/anomaly logic and never leaking fault IDs or fault wording into metrics/events.
