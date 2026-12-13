# Deployment and interview dashboard

## Decision

The Datalumina tutorial's separation of API and worker services, locked dependencies, loopback publishing, log rotation and SSH access are good production-oriented patterns. Its VPS and React admin CRUD are not necessary for this controlled portfolio. In particular, starting the general poller, manual poll endpoints or editing knowledge through a dashboard would conflict with the failed semantic gate and reproducible snapshot policy.

We use a non-root Docker container for the **credential-free replay API and UI only**, plus optional local database aggregate monitoring. The checked-in `run_worker()` guard refuses unattended startup. No new Python or JavaScript dependencies. No paid server is required.

## 1. Local interview demo (recommended)

```sh
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/dashboard/ . No `.env` is required in replay mode; the API does not import database configuration in this mode. The release overview presents revision-specific aggregate results from recorded runs; the historical review and case explorer use the unchanged safe projection of the actual reviewed candidate, not invented data. All 24 cases can be filtered. Six cases have short reviewed synthetic excerpts; all expose decisions, latency, rubric verdicts and retrieval section names. Baseline metrics are from the historical handoff. The dashboard does not replay model requests or simulate real database traffic.

If the application dependencies are not available, use only Python's static server:

```sh
python3 -m http.server 8000 --bind 127.0.0.1 --directory app/dashboard
```

Open http://127.0.0.1:8000/ . The evaluation and architecture views work, while live operations remain unavailable.

## 2. Containerized deployment (optional locally; exercised by CI)

Use a current Docker Engine / Compose V2 installation if available. The new `container-smoke` GitHub Actions job builds and starts the actual image; it must pass before the container is described as verified. A Docker Desktop install or paid VPS is not required to complete the local interview demonstration.

```sh
docker compose config --quiet
docker compose up -d --build --wait
docker compose ps
curl -fsS http://127.0.0.1:8000/health/live
curl -fsS http://127.0.0.1:8000/portfolio/mode
```

Expected mode `replay`, `autonomous_delivery_allowed: false`; liveness HTTP 200. The container's internal port is 8080, host port is 8000 bound to IPv4 loopback. Stop any local Uvicorn process using port 8000 first. `docker compose logs dashboard` shows startup and request errors. Stop with `docker compose down`. No poller service, no `.env` injection, and no customer data in the default container. The build uses uv 0.10.0 and locked production dependencies; Python base image tag is not an immutable digest. No claim of a bit-for-bit reproducible container or security certification. The image is non-root, read-only at runtime in Compose, with dropped capabilities, no-new-privileges and bounded log size. The liveness healthcheck is intentionally not a DB or AI release check.

For deployment to an existing VPS, follow the tutorial's SSH key, restricted firewall and non-root access setup. Do not buy a VPS simply for this demo. Do not start the tutorial's poller service. Keep the loopback Compose binding. If you own the server and have reviewed its security, forward only the replay port using SSH (`ssh -N -L 8000:127.0.0.1:8000 your-vps-alias`). The local aggregate operations API is not authenticated; keep it private and use the local instructions in [operations](portfolio-operations.md) instead. Real cloud production deployment would additionally require authentication/authorization, TLS where applicable, least-privilege database role, secret management, backups and access auditing, monitored service objectives and release approval.

## 3. Optional public link for recruiters (static assets only)

GitHub Pages can publish the sanitized dashboard without running a server or providing any Gemini, Gmail or PostgreSQL credentials. GitHub Free supports Pages for public repositories; private-repository availability depends on plan. Do not change repository visibility without auditing tracked files and history. If the main repository must remain private, use a separate public static-only repository or simply show the dashboard locally.

The included `portfolio-pages.yml` is manual (`workflow_dispatch`). After merging the reviewed workflow into the default branch:

1. Review exactly the four files in `app/dashboard/` that will be published.
2. In GitHub Settings → Pages → Build and deployment, select GitHub Actions as the source.
3. In Actions, select **Publish sanitized portfolio dashboard**, then **Run workflow** from the reviewed default branch. Inspect the successful run's deployment URL; do not guess the URL or claim deployment before the run succeeds.
4. Verify the public page shows the recorded evidence, not live DB information. The local-operations button is disabled on non-localhost origins; there are no email send, poll or knowledge-edit endpoints in this static deployment.

The workflow publishes the updated overview and unchanged historical case data through only `index.html`, `styles.css`, `dashboard.js` and `evaluation.json`. It does not package `.env`, raw evaluations, the database, logs, or the backend. A Pages site is public even when the source repository is private on an eligible plan; never publish confidential data. No automatic publication on push is configured.

## 4. Reproduce the public projection (offline)

```sh
uv run --locked python -m scripts.export_portfolio_evidence \
  --run eval_results/quality-candidate-20261212-154449.json \
  --snapshot eval_results/knowledge-v1.json \
  --review eval_results/candidate-review-approved.json \
  --output eval_results/portfolio-evidence-check.json
cmp app/dashboard/evaluation.json eval_results/portfolio-evidence-check.json
```

The exporter reuses the real scorer, refuses anything other than the known approved historical hashes, validates the exact public excerpts, and uses explicit allow-listed fields. It does not overwrite a report. `cmp` should produce no output when the serialized projections are identical. Use a new output filename if the file already exists. No database, Gmail or model calls.

## References reviewed for these decisions

- Datalumina: https://learn.datalumina.com/docs/customer-support-automation/server-setup
- Datalumina Docker deployment: https://learn.datalumina.com/docs/customer-support-automation/deploy
- Datalumina admin dashboard: https://learn.datalumina.com/docs/customer-support-automation/dashboard
- uv container patterns: https://docs.astral.sh/uv/guides/integration/docker/
- Docker port publishing: https://docs.docker.com/engine/network/port-publishing/
- GitHub Pages source configuration: https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site
