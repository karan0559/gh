# Render deploy test (M2)

A throwaway service that answers two questions before any real deployment work: does Render's free tier accept this Docker image, and does the planned dependency stack fit in its memory? M7 replaces it.

It serves synthetic figures only, needs no secrets, and has no authentication, so delete the service when the test is finished.

## Run locally

From the repo root, with Render's reported free limits applied:

```bash
docker build -f deploy/render_spike/Dockerfile -t insightpilot-spike .
docker run --rm --memory=512m --memory-swap=512m --cpus=0.1 -p 10000:10000 insightpilot-spike
```

Then open `http://localhost:10000/probe`.

## Run on Render

This needs your Render account. `render.yaml` in the repo root holds all the settings, including the free plan. Dashboard labels may differ slightly.

1. Sign in at https://dashboard.render.com and click **New > Blueprint**.
2. Click **Connect** next to the `gh` repo. You may first need to connect your GitHub account and give Render access to the repo.
3. Give the Blueprint a name, choose the `master` branch, and leave the Blueprint path as the default.
4. Review the changes. The service should show the **free** plan. **If it shows a price, or asks you to choose a paid plan or add a card, stop and tell me: that answers the first question.**
5. Click **Deploy Blueprint** and wait for the build to finish.
6. Send the service URL (`https://<your-service>.onrender.com`) to the agent, or any build error. The agent can run the remaining checks, including the wake-up time, because these two endpoints are public.
7. Delete the service when the test is finished.

## What to check in `/probe`

| Field | Expected | Meaning |
|---|---|---|
| `matches_committed_truth` | `true` | The image built the same dataset |
| `journal_mode`, `sidecar_files` | `delete`, `[]` | Read-only open leaves no extra files |
| `db_dir_writable` | `false` | The database directory is protected |
| `langgraph_runs`, `sqlglot_parses` | `true` | The stack works on this host |
| `peak_rss_mb` | Well under the limit | Memory headroom |
| `cgroup_memory_max`, `cgroup_cpu_max` | Render's limits, if exposed | Replaces third-party figures |
