# SwiftOps AI

SwiftOps AI is a Bengaluru HyperSpeed quick-commerce logistics command centre and reproducible SimPy digital twin featuring LightGBM H3 demand forecasting, rolling-horizon VRPTW batching, rider-safe constraints, ML ETA prediction, and event-driven disruption recovery.

## 3-Step Quickstart

1. **Start Backend (Terminal 1):**
   ```powershell
   cd backend; .\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
   ```
2. **Start Frontend (Terminal 2):**
   ```powershell
   cd frontend; npm run dev
   ```
3. **Open Workspace or Run CLI Comparison:**
   - Open <http://localhost:5173>, pick Scenario `A`–`D` under **02. Simulation Setup**, inspect the H3 heatmap & live disruption injection under **03. Live Network Map**, and view target badges under **05. Policy Comparison**.
   - CLI comparison: `cd backend; .\.venv\Scripts\python.exe -m app.simulation --scenario A --seed 42 --compare --no-persist`
   - Or run with Docker: `docker compose up --build`

## Requirements

- Node.js and npm
- Python 3.10 or newer

## Run the backend

From the project root:

```bash
python3 -m venv backend/.venv
source backend/.venv/bin/activate
python -m pip install -r backend/requirements.txt
cd backend
uvicorn app.main:app --reload
```

The health endpoint is available at <http://127.0.0.1:8000/api/health>.

## Simulation API snapshots

`POST /api/simulations` accepts an optional `snapshot_interval_minutes` (default `5`) alongside the simulation configuration. While the worker runs, retrieve captured frames with `GET /api/simulations/{job_id}/snapshots?after_sequence=0`; advance the cursor using the returned frame sequence numbers. The response includes job status and indicates whether retention evicted frames. Retention is bounded to 64 frames per job and 512 frames across the service.

An optional `rider_disruption` request object can enable one deterministic outage cohort with `affected_fleet_percentage` set to `20` or `40`, plus `start_time_minutes` and `duration_minutes`. The outage must end before the simulation cutoff. Completed results include the resolved rider IDs, schedule, and availability transitions under `result.rider_availability`. Snapshot riders expose `outage_active`, `return_pending`, and `scheduled_return_time_minutes` separately from their travel state. Omitting the object or setting `enabled` to `false` leaves rider availability unchanged.

The simulation fast-forwards in SimPy time and is not wall-clock paced. Snapshots expose sampled simulation state; they do not represent a live stream or guarantee that a client can poll between frames before a run completes.

## Policy Comparison API

`POST /api/comparisons` accepts a `config` object (`SimulationConfigRequest`), a `policies` list of at least two unique allow-listed policies (`baseline`, `fairness_aware`, `adaptive`, `joint_store_rider`), and `sla_minutes`, returning `202 Accepted` with a `job_id`. Comparison jobs share the bounded process-pool worker capacity with simulation jobs.

Poll job status with `GET /api/comparisons/{job_id}` and retrieve completed paired results and baseline deltas with `GET /api/comparisons/{job_id}/results` (returns `409 Conflict` while `queued` or `running`, `404 Not Found` for unknown IDs, and `500` if the job failed).

## Run the Digital Twin

The backend includes a reproducible SimPy delivery-network simulation. From the project root, activate the backend environment and run:

```bash
source backend/.venv/bin/activate
cd backend
python -m app.simulation --duration-minutes 240 --seed 42
```

The duration is in simulated minutes. Use the same seed and configuration to reproduce a run. The command prints a concise JSON summary with order/rider state counts, remaining inventory, and picker utilization. Python callers can inspect `SimulationResult.to_dict()` for individual entities and the event log. Travel time uses straight-line distance and a fixed average rider speed; routes and traffic are not modeled.

Run the backend tests from the `backend` directory:

```bash
python -m unittest discover -s tests -v
```

## Benchmark dispatch policies

From the project root, enter `backend/`, activate its environment, and run both dispatch policies on the same scenario for each seed:

```bash
cd backend
source .venv/bin/activate
python -m app.benchmarking \
  --duration-minutes 240 \
  --arrival-rate-per-hour 24 \
  --sla-minutes 30 \
  --seeds 1,2,3 \
  --output benchmark-results.json
```

Omit `--output` to print the JSON report to stdout. The report includes per-seed and aggregate metrics, scenario fingerprints, and adaptive percentage improvements. P95 delivery time uses the nearest-rank percentile across completed orders. SLA achievement is on-time deliveries divided by all generated orders; unfinished and out-of-stock orders count as misses. Rider utilization is reported as fleet busy time divided by total rider time and is not inherently better when higher. Decision latency measures wall-clock time spent in the dispatch policy's selection method and is machine-load sensitive.

## Experimental network-response dispatch

The experimental demand-weighted network-response dispatcher is isolated from the baseline and adaptive policies. Run 30 paired seeds for normal and higher-load demand from the `backend/` directory:

```bash
python -m app.benchmarking.network_response_experiment \
  --duration-minutes 240 \
  --normal-arrival-rate-per-hour 24 \
  --higher-load-arrival-rate-per-hour 48 \
  --sla-minutes 30 \
  --seeds 1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30 \
  --output network-response-experiment-30-seeds.json
```

The report contains per-seed paired metric differences, aggregates, and scenario fingerprints for baseline, adaptive, and experimental runs. Decision latency is wall-clock and machine-load sensitive; operational metrics are simulation outcomes, not real-world guarantees.

## Run the frontend

In a separate terminal, from the project root:

```bash
cd frontend
npm install
npm run dev
```

Open the local URL printed by Vite (typically <http://localhost:5173>).

The dashboard submits its default 240-minute simulation to the FastAPI service and polls for the completed result. Vite proxies `/api` requests to `http://127.0.0.1:8000` during development. To use a different API base URL, set `VITE_API_BASE_URL` in the frontend environment (for example, `VITE_API_BASE_URL=https://api.example.test/api`). A separately hosted frontend and API must be configured for cross-origin requests by the deployment.

## Dependencies

- Frontend runtime: React, React DOM, Lucide React, Recharts, React Leaflet, Leaflet
- Frontend development: Vite, TypeScript, React Vite plugin, React and Node type definitions, Tailwind CSS and its Vite plugin
- Backend: FastAPI, Uvicorn, SimPy

The map uses OpenStreetMap tiles and includes OpenStreetMap attribution.

## Deployment

### Backend (Render)

Deploy the FastAPI service as a single-worker web service so in-memory `SimulationJobManager` jobs and snapshots remain consistent across polling requests:

- **Root Directory:** `backend`
- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`
- **Environment Variables:**
  - `ALLOWED_ORIGINS`: Comma-separated allowed frontend origins (for example, `https://your-app.vercel.app`). Defaults to `http://localhost:5173,http://127.0.0.1:5173`.

### Frontend (Vercel)

Deploy the Vite React SPA separately on Vercel:

- **Root Directory:** `frontend`
- **Framework Preset:** `Vite`
- **Build Command:** `npm run build`
- **Output Directory:** `dist`
- **Environment Variables:**
  - `VITE_API_BASE_URL`: Public URL of the deployed backend API including `/api` (for example, `https://your-service.onrender.com/api`).
