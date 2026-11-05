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

This needs your Render account and the repo pushed to GitHub. Dashboard labels may differ slightly.

1. Create a new **Web Service** and connect the private GitHub repo.
2. Set the runtime to **Docker**, the Dockerfile path to `deploy/render_spike/Dockerfile`, and the build context to the repo root.
3. Choose the **Free** instance type. **If Free is not offered for Docker, stop: that answers the first question.** Do not pick a paid plan.
4. Deploy, then open `https://<your-service>.onrender.com/probe`.
5. Wait more than 15 minutes, then open `/health` and note how long it takes to wake.
6. Send back the `/probe` JSON, the wake time and any build errors.
7. Delete the service.

## What to check in `/probe`

| Field | Expected | Meaning |
|---|---|---|
| `matches_committed_truth` | `true` | The image built the same dataset |
| `journal_mode`, `sidecar_files` | `delete`, `[]` | Read-only open leaves no extra files |
| `db_dir_writable` | `false` | The database directory is protected |
| `langgraph_runs`, `sqlglot_parses` | `true` | The stack works on this host |
| `peak_rss_mb` | Well under the limit | Memory headroom |
| `cgroup_memory_max`, `cgroup_cpu_max` | Render's limits, if exposed | Replaces third-party figures |
