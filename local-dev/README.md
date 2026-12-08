# Local Kubernetes (kind)

Runs the whole portal on a local [kind](https://kind.sigs.k8s.io/) cluster with the real Helm
chart: the same manifests, probes, security settings and migrations-on-start as production.
Use it to check chart changes before they reach a real cluster. For day-to-day coding,
`docker compose` in the repo root is quicker.

| What | Where |
|---|---|
| Portal | http://localhost:3040 (dev sign-in) |
| Mailpit (emails the portal sent) | http://localhost:3041 |
| Fake Jira Data Center | http://localhost:3042 |
| Cluster / context | `devops-portal` / `kind-devops-portal` |
| Namespace | `devops-portal` |
| Database | in-cluster Postgres + pgvector (`task psql`, or `task db:forward` → `localhost:5434`) |
| Agent | `devops-portal-agent` Deployment (diagnosis runs, approved changes; the api runs email, SLA and Jira jobs itself) |

Compose uses 3030/8025/8031 and kind uses 3040–3042, so both can run at once. The port
mappings are fixed when the cluster is created; after changing `kind-config.yaml`, run
`task destroy && task up`.

## Needs

Docker, [kind](https://kind.sigs.k8s.io/docs/user/quick-start/#installation),
kubectl, [Helm](https://helm.sh/docs/intro/install/) and [Task](https://taskfile.dev/installation/).

```powershell
# Windows
winget install Kubernetes.kind Helm.Helm Task.Task Kubernetes.kubectl
```

```bash
# macOS
brew install kind helm go-task kubectl
```

`task tools` checks they're all there.

## Use it

```bash
cd local-dev
task up          # cluster + images + Postgres + secret + Helm release; safe to re-run
task redeploy    # after code changes: rebuild images, load them, restart the pods
task status      # pods, services, volumes
task logs -- api # or: agent, web, postgres
task psql        # SQL shell on the cluster database
task e2e         # Playwright tests against http://localhost:3040
task down        # uninstall the release (keeps cluster, database, attachments)
task destroy     # delete the cluster
```

`task` with no arguments lists everything.

## How it fits together

```
local-dev/
  kind-config.yaml        one node; NodePort 30080 -> localhost:3040
  manifests/postgres.yaml Postgres (pgvector) StatefulSet + Service, throwaway credentials
  manifests/mailpit.yaml  Mailpit: catches the portal's email (SMTP mailpit:1025)
  manifests/fake-jira.yaml a stand-in Jira Data Center, run from the API image
  values-local.yaml       chart values: dev sign-in, 1 replica, NodePort, local attachments volume
  Taskfile.yml            the commands above
```

- Images are built locally as `devops-portal-api:dev` / `devops-portal-web:dev` and loaded into
  kind with `kind load`. The chart uses `pullPolicy: Never`, so nothing is pulled from a registry.
- Every `kubectl` and `helm` call names `--context kind-devops-portal` explicitly. Your current
  kube context and your other clusters are never touched.
- The API's `PORTAL_DATABASE_URL` and dev sign-in secret are in the `devops-portal` Secret
  (`task secret`), just as a real deployment keeps them out of `values.yaml`.
- Attachments go to a PersistentVolumeClaim from kind's built-in local-path provisioner.
