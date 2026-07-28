# Private Cloud Run App

A complete, working example of deploying a containerized Python app to Google Cloud Run and putting it behind a login. Clone it, change the service name, deploy.

The app is a small FastAPI service that prints who you're signed in as. That's deliberately boring — the point of this repo is the deployment and auth scaffolding around it. Replace `app/main.py` with your real app and everything else keeps working.

---

## Contents

- [What you get](#what-you-get)
- [Repo layout](#repo-layout)
- [Prerequisites](#prerequisites)
- [Quick start](#quick-start)
- [Running locally](#running-locally)
- [Step-by-step deploy](#step-by-step-deploy)
  - [1. Project setup](#1-project-setup)
  - [2. First deploy](#2-first-deploy)
  - [3. Turn on IAP](#3-turn-on-iap)
  - [4. Grant users access](#4-grant-users-access)
  - [5. Lock down the JWT audience](#5-lock-down-the-jwt-audience)
- [Auth modes explained](#auth-modes-explained)
- [Secrets](#secrets)
- [Continuous deployment](#continuous-deployment)
- [Custom domains](#custom-domains)
- [Connecting a database](#connecting-a-database)
- [Configuration reference](#configuration-reference)
- [Costs](#costs)
- [Troubleshooting](#troubleshooting)
- [Adapting this to your own app](#adapting-this-to-your-own-app)
- [Teardown](#teardown)

---

## What you get

- A Dockerfile that follows Cloud Run's requirements (correct `PORT` binding, non-root user, cached dependency layer)
- A deploy script that enables APIs, deploys, and configures IAP in one command
- Real IAP JWT verification in the app — not just trusting a header
- A basic-auth fallback for demos, and a no-auth mode for local development
- A GitHub Actions workflow using Workload Identity Federation, so no service account keys are stored anywhere
- A Makefile wrapping the gcloud commands you'll actually run

---

## Repo layout

```
.
├── app/
│   ├── __init__.py
│   └── main.py               # FastAPI app + auth logic
├── .github/workflows/
│   └── deploy.yml            # CI/CD via Workload Identity Federation
├── Dockerfile
├── .dockerignore             # keeps .git, .env, venvs out of the image
├── .env.example
├── deploy.sh                 # one-shot deploy + IAP setup
├── Makefile
├── requirements.txt
└── README.md
```

---

## Prerequisites

- A Google Cloud project with **billing enabled** (Cloud Run's free tier is generous, but the project still needs a billing account attached)
- The [gcloud CLI](https://cloud.google.com/sdk/docs/install), authenticated:
  ```bash
  gcloud auth login
  gcloud config set project YOUR_PROJECT_ID
  ```
- Docker, only if you want to build locally. Cloud Build handles the real builds.
- Python 3.12+ for local development.

---

## Quick start

```bash
gcloud config set project YOUR_PROJECT_ID
./deploy.sh you@example.com
```

That enables the required APIs, builds your Dockerfile with Cloud Build, deploys to Cloud Run, turns on IAP, and grants `you@example.com` access. Give it 3–5 minutes on the first run, then open the URL it prints. You should get a Google sign-in screen.

If you'd rather understand each piece, do the [step-by-step deploy](#step-by-step-deploy) instead.

---

## Running locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
make run            # http://localhost:8080, no auth
```

To test in a container, the way Cloud Run will run it:

```bash
make docker-run
```

To exercise the basic-auth path locally:

```bash
AUTH_MODE=basic BASIC_AUTH_USER=admin BASIC_AUTH_PASSWORD=hunter2 \
  uvicorn app.main:app --port 8080
```

You can't fully test IAP locally — IAP only exists in front of a deployed service. `make run` uses `AUTH_MODE=none` for that reason.

---

## Step-by-step deploy

### 1. Project setup

```bash
export PROJECT_ID=your-project-id
export REGION=us-central1
export SERVICE=private-app

gcloud config set project $PROJECT_ID

gcloud services enable \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  iap.googleapis.com \
  secretmanager.googleapis.com
```

Enabling APIs takes a minute or two the first time and is idempotent afterwards.

### 2. First deploy

```bash
gcloud run deploy $SERVICE \
  --source . \
  --region $REGION \
  --allow-unauthenticated \
  --set-env-vars AUTH_MODE=none
```

`--source .` is doing a lot of work here: it uploads your directory, finds the Dockerfile, builds it with Cloud Build, pushes the image to Artifact Registry, and creates the service. No manual `docker build`, no image tags to manage.

Open the printed URL and confirm the app loads. It's public at this point — that's fine, it's a placeholder page and we're about to close it off.

### 3. Turn on IAP

```bash
gcloud run deploy $SERVICE \
  --source . \
  --region $REGION \
  --allow-unauthenticated \
  --set-env-vars AUTH_MODE=iap \
  --iap
```

Two things are happening, and the combination confuses almost everyone the first time:

- `--allow-unauthenticated` stays on. It means "don't require a Google OIDC token at the Cloud Run layer." IAP is a separate layer sitting *in front*, and it's the thing doing the gating now.
- `--iap` puts Identity-Aware Proxy in front of the service. Requests must pass IAP before they reach your container.

Reload the URL. You should now hit a Google sign-in page, and after signing in, a 403 — because you haven't granted yourself access yet.

> On some older projects the direct `--iap` flag isn't available and you need the load-balancer path instead: create a global external HTTPS load balancer with a serverless NEG pointing at the Cloud Run service, then enable IAP on the backend service. Same end result, roughly 20 minutes more setup. Try `--iap` first.

### 4. Grant users access

IAP access needs two roles. Missing the second one is the most common cause of "I signed in and got a 403":

```bash
gcloud beta run services add-iam-policy-binding $SERVICE \
  --region $REGION \
  --member "user:you@example.com" \
  --role "roles/run.invoker"

gcloud beta run services add-iam-policy-binding $SERVICE \
  --region $REGION \
  --member "user:you@example.com" \
  --role "roles/iap.httpsResourceAccessor"
```

Or just `make grant EMAIL=you@example.com`.

For more than a couple of people, use a Google Group and grant the group once:

```bash
--member "group:eng-team@example.com"
```

Then managing access is adding and removing people from the group — no gcloud, no redeploys. Personal Gmail addresses work fine as members; you don't need Workspace.

Changes take up to a few minutes to propagate. If access seems wrong, wait five minutes before debugging.

### 5. Lock down the JWT audience

The app verifies IAP's signed JWT rather than trusting a plaintext header. To make that verification strict, it needs to know the expected `aud` claim.

Deploy first, then hit `/whoami` while signed in and check the logs, or decode the assertion. The simplest reliable way to find the value:

```bash
make logs
```

...then load the page and look for the audience in the verification output. It looks like one of:

```
/projects/PROJECT_NUMBER/locations/REGION/services/SERVICE_NAME     # direct Cloud Run IAP
/projects/PROJECT_NUMBER/global/backendServices/BACKEND_SERVICE_ID  # load-balancer IAP
```

Get your project number with:

```bash
gcloud projects describe $PROJECT_ID --format='value(projectNumber)'
```

Then set it:

```bash
gcloud run services update $SERVICE --region $REGION \
  --set-env-vars AUTH_MODE=iap,IAP_AUDIENCE=/projects/123456789/locations/us-central1/services/private-app
```

**Why bother:** without an audience check, a valid IAP token issued for *any* IAP-protected resource would pass signature verification. Checking `aud` ensures the token was minted for your service specifically. The app works without it, but set it before you put anything sensitive behind this.

---

## Auth modes explained

Set with the `AUTH_MODE` environment variable.

| Mode | Who it's for | How it works |
|---|---|---|
| `iap` | Users with Google accounts (including personal Gmail) | IAP handles login; app verifies the signed JWT. No auth code, no password storage, revoke via IAM. |
| `basic` | A demo or an internal staging box | HTTP Basic against env vars, compared in constant time. Credentials are shared and unrevocable per-user. |
| `none` | Local development only | No checks. Never deploy with this. |

**What about users without Google accounts?** Neither of the above. Keep `--allow-unauthenticated`, drop IAP, and handle auth inside the app with Firebase Auth (natural fit on GCP, generous free tier), Auth0, or Clerk. That's a different shape of app than this repo — you'd add a login page, sessions, and a user store — but the Dockerfile and deploy pipeline here work unchanged.

Note that `/healthz` is intentionally unauthenticated in `basic` and `none` modes so uptime checks can reach it. Under IAP, IAP gates everything including `/healthz`, so external uptime monitoring needs a service account with `roles/iap.httpsResourceAccessor` sending an OIDC token.

---

## Secrets

Don't put secrets in `--set-env-vars`; they're visible in the service description and in your shell history. Use Secret Manager:

```bash
# Create
echo -n "super-secret-value" | gcloud secrets create db-password --data-file=-

# Grant the runtime service account read access
PROJECT_NUMBER=$(gcloud projects describe $PROJECT_ID --format='value(projectNumber)')
gcloud secrets add-iam-policy-binding db-password \
  --member "serviceAccount:${PROJECT_NUMBER}-compute@developer.gserviceaccount.com" \
  --role "roles/secretmanager.secretAccessor"

# Mount as an env var
gcloud run services update $SERVICE --region $REGION \
  --set-secrets DB_PASSWORD=db-password:latest
```

In the app it's just `os.environ["DB_PASSWORD"]`. Using `:latest` means rotating the secret and redeploying picks up the new value; pin to a version number if you want explicit control.

To update a secret's value:

```bash
echo -n "new-value" | gcloud secrets versions add db-password --data-file=-
```

---

## Continuous deployment

### Option A: Cloud Run's built-in GitHub integration (easiest)

Cloud Run console → your service → **Set up continuous deployment** → connect the repo → pick a branch and the Dockerfile path. Every push rebuilds and redeploys. Nothing to configure in this repo.

### Option B: GitHub Actions (included)

`.github/workflows/deploy.yml` deploys on every push to `main` using Workload Identity Federation, so there are no service account keys sitting in GitHub secrets. Setup:

```bash
PROJECT_ID=your-project-id
PROJECT_NUMBER=$(gcloud projects describe $PROJECT_ID --format='value(projectNumber)')
GH_REPO="your-org/your-repo"

gcloud iam service-accounts create github-deployer \
  --display-name "GitHub Actions deployer"

SA="github-deployer@${PROJECT_ID}.iam.gserviceaccount.com"

for ROLE in roles/run.admin roles/cloudbuild.builds.editor \
            roles/artifactregistry.admin roles/iam.serviceAccountUser \
            roles/storage.admin; do
  gcloud projects add-iam-policy-binding $PROJECT_ID \
    --member "serviceAccount:$SA" --role "$ROLE"
done

gcloud iam workload-identity-pools create github-pool --location global

gcloud iam workload-identity-pools providers create-oidc github-provider \
  --location global --workload-identity-pool github-pool \
  --issuer-uri "https://token.actions.githubusercontent.com" \
  --attribute-mapping "google.subject=assertion.sub,attribute.repository=assertion.repository" \
  --attribute-condition "assertion.repository=='${GH_REPO}'"

gcloud iam service-accounts add-iam-policy-binding $SA \
  --role roles/iam.workloadIdentityUser \
  --member "principalSet://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/github-pool/attributes/repository/${GH_REPO}"
```

Then add two GitHub repository secrets:

- `WIF_PROVIDER` → `projects/PROJECT_NUMBER/locations/global/workloadIdentityPools/github-pool/providers/github-provider`
- `WIF_SERVICE_ACCOUNT` → `github-deployer@PROJECT_ID.iam.gserviceaccount.com`

The `attribute-condition` restricting to your repo matters — without it, any GitHub repo could impersonate the service account.

---

## Custom domains

```bash
gcloud beta run domain-mappings create \
  --service $SERVICE --domain app.example.com --region $REGION
```

It prints DNS records to add at your registrar. TLS certificates are provisioned and renewed automatically; allow up to an hour for the cert to go live.

Domain mappings aren't available in every region. If yours isn't supported, put a global external HTTPS load balancer in front instead — which is also what you'd do if you want Cloud Armor, CDN, or a WAF.

---

## Connecting a database

For Cloud SQL, add the instance and the connection string:

```bash
gcloud run services update $SERVICE --region $REGION \
  --add-cloudsql-instances $PROJECT_ID:$REGION:my-instance \
  --set-env-vars DB_HOST=/cloudsql/$PROJECT_ID:$REGION:my-instance
```

Cloud Run mounts a Unix socket at that path — no proxy sidecar, no IP allowlisting. The runtime service account needs `roles/cloudsql.client`.

Because Cloud Run scales to zero and spins up many instances under load, use a small connection pool per instance (`pool_size=2` or so) or you'll exhaust the database's connection limit during a traffic spike. Consider Cloud SQL connection pooling or a serverless-friendly database if that becomes a problem.

---

## Configuration reference

Deploy flags worth knowing:

| Flag | Effect |
|---|---|
| `--memory 512Mi` | Per-instance memory. Raise if you see OOM kills in logs. |
| `--cpu 1` | vCPUs per instance. |
| `--min-instances 1` | Keeps one warm instance; eliminates cold starts, costs a few dollars a month. |
| `--max-instances 5` | Hard cap on scale-out. **Set this.** It's your protection against a runaway bill. |
| `--concurrency 80` | Simultaneous requests per instance. Lower it for CPU-heavy work. |
| `--timeout 300` | Max request duration, up to 3600s. |
| `--set-env-vars K=V` | Plain config. |
| `--set-secrets K=name:latest` | Secret Manager values. |
| `--service-account SA` | Run as a dedicated least-privilege identity instead of the default compute SA. Worth doing for anything real. |

App environment variables:

| Variable | Default | Purpose |
|---|---|---|
| `PORT` | `8080` | Injected by Cloud Run. Always bind to it. |
| `AUTH_MODE` | `none` | `iap`, `basic`, or `none`. |
| `IAP_AUDIENCE` | *(empty)* | Expected JWT `aud`. Set in production. |
| `BASIC_AUTH_USER` / `BASIC_AUTH_PASSWORD` | *(empty)* | Only for `basic` mode. |
| `K_REVISION` | — | Set by Cloud Run; useful for confirming which revision is serving. |

---

## Costs

Cloud Run bills per request and per 100ms of CPU/memory while a request is in flight. Idle services that scale to zero cost nothing to run.

The perpetual free tier covers roughly 2 million requests, 360,000 GB-seconds of memory, and 180,000 vCPU-seconds per month. A small internal app comfortably fits inside it. IAP itself is free.

What actually costs money: `--min-instances 1` (billed continuously, a few dollars a month), Artifact Registry storage for old images (pennies, but set a cleanup policy), and egress bandwidth. Set a billing budget alert regardless — and set `--max-instances`.

---

## Troubleshooting

**Container failed to start / "failed to listen on PORT"**
Your app isn't binding to `0.0.0.0:$PORT`. Binding to `127.0.0.1` or hardcoding a port fails, because health checks come from outside the container. This is the number one cause of failed deploys.

**403 after signing in with Google**
Missing `roles/iap.httpsResourceAccessor` — most people grant only `run.invoker`. Grant both, then wait a few minutes for propagation.

**No login prompt, just a 403 from a browser**
You probably used `--no-allow-unauthenticated` expecting a password gate. That flag requires a Google-signed OIDC token on every request; it's for service-to-service auth, not humans. Browsers get a bare 403. Use IAP for human access, and keep `--allow-unauthenticated` on when IAP is doing the gating.

**401 "Missing IAP assertion" in `iap` mode**
Traffic is reaching the container without passing through IAP, or IAP hasn't finished provisioning. Confirm with `gcloud run services describe $SERVICE --region $REGION` that IAP is enabled, and wait a few minutes after enabling it.

**IAP verification fails with an audience mismatch**
`IAP_AUDIENCE` doesn't match the actual `aud` claim. Clear the variable, check the logs for the real value, then set it exactly.

**Build succeeds but the deploy fails**
Check `--memory`; a container that OOMs during startup shows up as a start failure. Also check that `requirements.txt` pins versions — an unpinned transitive dependency can break a build that worked yesterday.

**Useful commands**

```bash
make logs                                    # tail logs
gcloud run revisions list --service $SERVICE --region $REGION
gcloud builds list --limit 5                 # recent builds
gcloud builds log BUILD_ID                   # why a build failed
```

**Rolling back** — revisions are immutable, so rollback is a traffic shift:

```bash
gcloud run services update-traffic $SERVICE \
  --region $REGION --to-revisions REVISION_NAME=100
```

---

## Adapting this to your own app

1. Replace `app/main.py` with your application. Keep the `PORT` binding and an unauthenticated health endpoint.
2. Update `requirements.txt`, and the `CMD` in the Dockerfile if you're not using uvicorn. Django or Flask would use gunicorn: `CMD exec gunicorn --bind 0.0.0.0:$PORT --workers 1 --threads 8 myproject.wsgi`.
3. Not Python? Only the Dockerfile changes. Everything else — deploy script, IAP setup, CI/CD, Makefile — is language-agnostic.
4. Keeping IAP: port the `_verify_iap` function, or simply trust the `X-Goog-Authenticated-User-Email` header *if and only if* you're certain nothing can reach the container except through IAP. Verifying the JWT is the safer default and is why this repo does it.

**When Cloud Run isn't the right fit:** persistent local disk, long-running background workers, WebSocket connections beyond an hour, or anything needing a static outbound IP without a NAT gateway. Compute Engine or GKE Autopilot handle those better. For ordinary web apps and APIs, Cloud Run is the right call.

---

## Teardown

```bash
make destroy                                  # delete the service
gcloud artifacts repositories delete cloud-run-source-deploy \
  --location $REGION                          # delete stored images
```

Deleting the service stops all charges immediately. Images left in Artifact Registry keep costing a trivial amount, so clean those up too.
