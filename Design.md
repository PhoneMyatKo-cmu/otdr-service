# EXFO OTDR Service: Design

> Status: living document. Sections marked **(draft)** are still under discussion.

## 1. Goal
A FastAPI backend that runs OTDR measurements on an EXFO unit through its REST API, saves every result permanently in SQLite, and serves status, results and traces to a UI.

## 2. Device facts (observed)
| Topic | Behaviour |
|---|---|
| Concurrency | One test at a time. POST while busy returns `409` with body `{"status":409,"code":429,"message":"A measurement is already in progress."}` |
| Start | `POST /api/measurements` returns the measurement id |
| Status | `GET /api/measurements` (newest first, last ~2 only) and `GET /api/measurements/{id}` |
| Status values seen | `InProgress` (no `resultId`, `duration` counts up live), `Completed` (`resultId` present) |
| Failure value | **Unknown**: not yet observed |
| Results | `GET /api/results/{resultId}?format=Cidm` / `?format=Sor` (optional `api-version=1`, default `1`) |
| Retention | Only the last ~2 measurements/results. The previous result survives until the next test **finishes** |
| Timing | Actual duration ≈ requested duration + ~1.9 s analysis |
| Control | Only our service triggers tests |
| Auth | `POST /api/account/login` (`application/x-www-form-urlencoded`, `grant_type=password`) returns `access_token` + `expires_in: 1800`; no refresh endpoint—re-POST to renew |
| TLS | Device uses a private CA; verify with a CA bundle, hostname check disabled |

### Sample: measurement while running
```json
{ "acquisition": "AdHoc", "duration": "PT8.4862075S", "id": "f5766cb6-...",
  "outputPort": {"port": "1", "serialNumber": "1706019"},
  "status": "InProgress", "type": "Otdr",
  "startTime": "2026-12-03T03:33:24.8722666Z", "testSetupId": "0" }
```
When completed, the same object has `"status": "Completed"` and `"resultId": "<same id>"`.

## 3. Sources of truth
- **Device**: what is happening *right now*.
- **SQLite**: history, results, and our own state.
- Our own primary key. The device measurement id is a unique, nullable column (null while `PENDING`).
- Use the `resultId` field for result calls; don't assume it equals `id`.

## 4. Measurement state machine
```mermaid
stateDiagram-v2
    [*] --> PENDING: client request, row inserted
    PENDING --> REJECTED: device 409 (busy)
    PENDING --> FAILED: POST error / stale PENDING
    PENDING --> RUNNING: POST ok, device id saved
    RUNNING --> RUNNING: InProgress / unknown status
    RUNNING --> FETCHING_RESULT: Completed and resultId present
    RUNNING --> TIMED_OUT: deadline passed
    RUNNING --> FAILED: measurement vanished from device
    FETCHING_RESULT --> COMPLETED: CIDM + SOR saved
    FETCHING_RESULT --> FETCHING_RESULT: download error, retry
    FETCHING_RESULT --> FAILED: retries exhausted
```
- **Active states:** `PENDING`, `RUNNING`, `FETCHING_RESULT`. "Device busy" means an active row exists.
- **Terminal states:** `COMPLETED`, `REJECTED`, `TIMED_OUT`, `FAILED`.
- **Deadline** = `started_at` + requested duration + grace (start with ~10 s).
- **Progress** = live device `duration` / requested duration, capped at 95% until `COMPLETED`.
- Results are fetched and saved **before** `COMPLETED`; until then the device counts as busy. Results therefore can't be evicted before they're saved.

### Device status mapping
| Device response | Action |
|---|---|
| `InProgress` | stay `RUNNING`, update progress |
| `Completed` + `resultId` | go to `FETCHING_RESULT` |
| unknown status value | log a warning, store it in `device_status`, stay `RUNNING`; the deadline is the backstop |
| 404 on `/measurements/{id}` while `RUNNING` | `FAILED` ("measurement lost on device") |

## 5. Measurement status ≠ analysis outcome
These are separate dimensions. A `COMPLETED` measurement may still show "no fiber" (`Length 0.0`, a single EndOfFiber event at 0 m, `LiveFiberPower <-58`).
Analysis fields: `GlobalVerdict`, `LinkResults.Length/Loss`, `metadata.AnalysisStatus/HasError/HasFault`, `Events`.

## 6. Storage (SQLite)
- **measurements**: `id` (auto-increment integer PK), `device_measurement_id` (unique, nullable), `device_result_id`, `port` (int, 1..64, indexed), `status`, `device_status`, `parameters` (JSON), `created_at`, `started_at`, `deadline`, `finished_at`, `progress`, `fetch_attempts`, `error_code`, `error_message`.
- **results** (one-to-one): `measurement_id`, `cidm` (raw JSON, optionally gzipped), `sor` (blob), summary columns: `length_m`, `loss_db`, `global_verdict`, `analysis_status`, `has_fault`, `has_error`, `wavelength_nm`, `pulse_ns`, `range_m`, `injection_level_db`, `event_count`.
- **events** (optional, one-to-many): `event_number`, `position_m`, `loss_db`, `reflectance_db`, `type`, `status`.
- The Summary format is not stored; the CIDM contains all of it.
- Single-active invariant enforced by the DB:
  ```sql
  CREATE UNIQUE INDEX one_active_measurement
    ON measurements((1)) WHERE status IN ('PENDING','RUNNING','FETCHING_RESULT');
  ```

### Parsing rules (CIDM)
- Numbers arrive as strings: `"NaN"` → null; `"<-58.36"` → raw text plus a "below range" flag.
- `brief.MeasurementId` is all zeros, so use the outer `id` / `metadata.ResultId`.
- `TestDuration` = requested acquisition time; measurement `duration` = elapsed time. Keep both.
- `startTime` has 7 fractional-second digits, so check that the datetime parsing handles it.
- Always keep the raw payload. A summary-parse failure must not block saving the result.

## 7. Trace for the UI
- Source: `DataPoints.Points` (base64), `NumberOfPoints`, `Resolution` (m/point), `FirstPointPosition` / `SpanStartDistance`.
- Hypothesis: uint16 little-endian, dB × 1000. **Verify** against the SOR file (same trace, DataPts section, e.g. using `pyotdr`).
- Decode on read from the stored CIDM. For long ranges, downsample with min/max per bucket so reflective spikes survive.
- Response shape: `{start_m, resolution_m, unit: "dB", y: [...], events: [{position_m, type, loss_db, reflectance_db}]}`. The client derives x.

## 8. Background poller
- **One loop** started in FastAPI `lifespan`, cancelled on shutdown. No Celery, no per-measurement tasks.
- The loop is stateless: each tick reads the active row from the DB and advances it **one step**. Crash recovery comes for free.
- All logic lives in `MeasurementService.tick()`; the worker only schedules it:
  ```python
  async def run_poller(service, interval: float = 1.0):
      while True:
          try:
              await service.tick()
          except Exception:
              logger.exception("poller tick failed")
          await asyncio.sleep(interval)
  ```
- **Division of work:**
  - The `POST` handler inserts `PENDING`, calls the device, and sets `RUNNING`, `REJECTED` or `FAILED` (immediate 202/409 for the client).
  - The poller handles `RUNNING`, `FETCHING_RESULT`, and stale `PENDING`.
- **Constraint:** run uvicorn with a single worker (`--workers 1`).

### Code layout
```
app/
  external/otdr_client.py                 # httpx.AsyncClient wrapper (shared instance)
  repositories/measurement_repository.py  # SQLite access
  services/measurement_service.py         # start_measurement(), get(), tick()
  workers/measurement_poller.py           # run_poller loop
  main.py                                 # lifespan: client + db on app.state, start/cancel poller
```

## 9. tick() behaviour

### Decisions
| Topic | Decision |
|---|---|
| 404 on `/measurements/{id}` | First 404 → `FAILED` (no consecutive-count tolerance) |
| Result fetch retries | Max **5 attempts** (1 per tick, no backoff), then `FAILED` |
| `Completed` → fetch | Transition only; the fetch happens on the **next tick** |
| Device completes after `TIMED_OUT` | **Not recovered**; terminal states are final |
| Partial fetch (CIDM ok, SOR fails) | **Retry both** formats; nothing saved until both succeed |

```
tick():
  m = repo.get_active()
  if m is None:                         return
  PENDING:          if older than pending_timeout -> FAILED("stale pending")
  RUNNING:          poll_running(m)
  FETCHING_RESULT:  fetch_results(m)
```
**poll_running**
1. `GET /measurements/{device_measurement_id}`
   - network error / 5xx / unrecoverable auth error: log and return (the deadline is the backstop)
   - 404: `FAILED` ("measurement lost on device")
   - 200: save `device_status` and progress
     - `Completed` + `resultId`: save `device_result_id`, go to `FETCHING_RESULT`
     - unknown status: warn (only when it changes)
2. If still `RUNNING` and `now > deadline`: `TIMED_OUT`

*(401 refresh + single retry is handled transparently inside `OtdrClient`.)*

**fetch_results**
1. Fetch CIDM and SOR.
2. Success: in **one transaction**, insert the results row (raw + parsed summary) and set `COMPLETED`.
3. Failure (either format): increment `fetch_attempts`; if it reaches 5, `FAILED` ("result download failed").

**Rules**
- Every transition is a conditional update: `UPDATE ... WHERE id=? AND status=<expected>`.
- One device call (or one fetch step) per tick. Never wait inside a tick.
- `pending_timeout` must be greater than the HTTP client timeout.

## 10. Auth & token lifecycle
- **Downstream (UI → our FastAPI API):** open (no auth) for now during internal/LAN development; add via FastAPI router dependencies later without changing core logic. Never expose the EXFO device token to clients.
- **Upstream (our backend → EXFO device):** encapsulated inside `OtdrClient` (or a small `TokenManager` it owns).
  - **Storage:** in-memory only (re-login on startup / first request).
  - **Credentials:** stored in `.env` and loaded as `SecretStr` in `app/core/config.py`.
  - **Login:** `POST /api/account/login` with `application/x-www-form-urlencoded` (`grant_type=password`, `username`, `password`); re-POST credentials to renew (no refresh endpoint).
  - **Proactive renewal:** use `expires_in` from the login response directly (`expires_at = time.monotonic() + expires_in - 60`, 60 s buffer)—no JWT decoding needed and immune to host-vs-device clock skew.
  - **Reactive fallback:** on HTTP `401`, force a re-login and **retry the request once**.
  - **Concurrency:** guard login/renewal with an `asyncio.Lock` (double-checked locking) so concurrent API requests and poller ticks never trigger duplicate logins.

## 11. API contract (`/api/v1`)
All result resources are nested under `/measurements/{id}/...` because measurements and results are strictly 1-to-1 in our backend (unlike the device API, where results can come from scheduled jobs/baselines).

### Endpoints
| Method & Path | Purpose | Status Codes |
|---|---|---|
| `GET /api/v1/health` | Service health | `200` |
| `GET /api/v1/device/status` | Idle/busy status + `active_measurement_id` & progress | `200` |
| `POST /api/v1/measurements` | Start a new OTDR measurement | `202`, `409`, `422`, `502` |
| `GET /api/v1/measurements` | Paginated history (`?limit=20&offset=0&status=&port=`), newest first, summary only | `200` |
| `GET /api/v1/measurements/{id}` | Poll status, progress, error, and analysis summary once `COMPLETED` (no trace array) | `200`, `404` |
| `GET /api/v1/measurements/{id}/trace` | Decoded trace curve + events for charting (optional `?max_points=...`) | `200`, `404`, `409` (not completed) |
| `GET /api/v1/measurements/{id}/sor` | Download raw `.sor` binary (`application/octet-stream`) | `200`, `404`, `409` (not completed) |
| `GET /api/v1/measurements/{id}/cidm` | Raw CIDM JSON for debugging/export | `200`, `404`, `409` (not completed) |

### Request & response conventions
- **IDs:** auto-increment integer (`1, 2, 3, ...`).
- **Human-friendly input units on `POST /measurements`:** e.g. `wavelength_nm` (1650), `pulse_ns` (3), `duration_s` (15); `OtdrClient` converts to EXFO SI units (`1.65e-6`, `3e-9`).
- **Ports:** configurable `1..64` (default `1`); unit `serial_number` defaults from `.env`.
- **Structured errors** (especially `409` busy):
  ```json
  {
    "code": "DEVICE_BUSY",
    "message": "A measurement is already in progress.",
    "active_measurement_id": 42
  }
  ```

## 12. EXFO Device API Reference

### Authenticate
- **Request:** `POST /api/account/login`
- **Content-Type:** `application/x-www-form-urlencoded` *(in `httpx`, pass `data={...}`, NOT `json={...}`)*
  ```
  grant_type=password&username=<user>&password=<pass>
  ```
- **Response (`200`):**
  ```json
  { "access_token": "<jwt>", "token_type": "Bearer", "expires_in": 1800 }
  ```

### Start measurement
- **Request:** `POST /api/measurements` (`Authorization: Bearer <token>`, `application/json`)
  ```json
  {
    "acquisition": "AdHoc",
    "type": "Otdr",
    "opticalPath": [{ "port": "1", "serialNumber": "1706019" }],
    "otdrParameters": {
      "autoSettings": false,
      "duration": 15,
      "pulse": 3e-9,
      "wavelength": 1.65e-6,
      "spliceLossThreshold": 0.02,
      "reflectanceThreshold": -75,
      "endOfFiberThreshold": 4
    }
  }
  ```
- **Response:** `200`/`201` returns the measurement UUID string; `409` (`code: 429`) if busy.

### Poll measurement
- **Request:** `GET /api/measurements/{device_measurement_id}` (`Authorization: Bearer <token>`)
- **Response (`200`):** JSON with `status` (`InProgress` | `Completed`), `duration` (ISO 8601), `startTime`, and `resultId` (present once `Completed`).

### Fetch result
- **Request:** `GET /api/results/{resultId}?format=<Cidm|Sor>` *(optional `api-version=1`, defaults to `1`)*
- **Response (`200`):**
  - `format=Cidm` → JSON (`response.json()`)
  - `format=Sor` → binary `.sor` bytes (`response.content`)

## 13. MQTT result publishing
- After CIDM and SOR have been fetched and the result is saved, the poller publishes one JSON message to `otdr/measurement_result`.
- The publisher connects to `MQTT_BROKER` and `MQTT_PORT` (defaults: `localhost:1883`); configure these to the broker's reachable host and port.
- QoS is `0` and retain is `false`.
- Payload:
  ```json
  {
    "measurement_id": "1",
    "status": "complete",
    "result": {}
  }
  ```
  `measurement_id` is the service's measurement ID as a string, and `result` contains the device's CIDM JSON object.

## 14. Open items
- Failure or abort status value from the EXFO device.
- Does the device have a cancel endpoint (e.g. `DELETE /api/measurements/{id}`)?
- Verify CIDM `DataPoints.Points` decoding (uint16 LE, dB × 1000) against the `.sor` file.
