# ADR 0006: Host on Render's free tier and accept its durability limits

**Status:** accepted, 5 Nov 2026

## Context

The project needs a live URL and must not assume paid hosting. Options were compared on 5 Nov 2026 in `docs/PLAN.md` section 5.

## Decision

Deploy one Docker container to a Render free web service from `render.yaml`. Build `sales.db` into the image. Keep `app.db` and the checkpoints in `var/`. Turn auto-deploy off so a half-finished push cannot break a live demo. Provide Docker Compose with a named volume for anything that needs durability.

## Alternatives rejected

- **Hugging Face Spaces (Docker).** Its docs say Docker Spaces need a paid plan.
- **Fly.io, Railway, Koyeb.** No clear continuing free plan; sources were reported or conflicting.
- **Google Cloud Run.** Likely needs a billing account, which conflicts with the free-only rule.

## Consequences

- **The filesystem is ephemeral.** `app.db` is lost on spin-down, restart or redeploy, including approvals, audit rows and pending runs. This was observed on 6 Nov: a request made before a redeploy returned 404 afterwards. The audit trail on Render is therefore a demo, not a record. Compose keeps it.
- The service sleeps after 15 minutes idle. Wake-up took 22.5 s in the M2 test, so open the URL a minute before a demo.
- 512 MiB and 0.15 CPU were seen in the container. A root-cause run with the LLM took 95 s on 6 Nov.
- Every update needs a manual deploy click.
