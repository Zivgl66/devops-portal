# AWS setup: RDS for PostgreSQL + Bedrock

The portal runs on your on-prem Kubernetes. In production it uses two AWS services:

- **Amazon RDS for PostgreSQL** as its only database: tickets and everything else, plus the
  assistant's memory (pgvector).
- **Amazon Bedrock** for Claude (the assistant) and an embedding model (Titan Text Embeddings V2),
  most likely through your LiteLLM proxy, or directly.

Locally nothing here is needed: docker compose and the kind cluster run a `pgvector/pgvector:pg16`
Postgres and a fake LLM gateway.

---

## 1. RDS for PostgreSQL

### Instance

| Setting | Recommendation |
|---|---|
| Engine | PostgreSQL **16** (15.2+ works). pgvector ships with RDS from 15.2 / 16.x |
| Class | Start small (e.g. `db.t4g.medium` / `db.m7g.large`), Multi-AZ for production |
| Storage | gp3, 50 GB to start, storage autoscaling on |
| Encryption | At rest with KMS (default key is fine) |
| Parameter group | Custom group: `rds.force_ssl = 1`; optional `shared_preload_libraries` unchanged (pgvector needs no preload) |
| Backups | 7+ days, plus snapshots before upgrades |
| Public access | **No**. Reach it over your network path from the cluster (below) |

### Database, users and pgvector

As the master user (it has `rds_superuser`):

```sql
CREATE DATABASE devops_portal;
\c devops_portal
CREATE EXTENSION IF NOT EXISTS vector;          -- needs rds_superuser; once per database
CREATE USER portal_app WITH PASSWORD '...';      -- or use IAM auth later, see below
GRANT ALL ON DATABASE devops_portal TO portal_app;
GRANT ALL ON SCHEMA public TO portal_app;
```

The migrations (the API's init container runs `alembic upgrade head`) create the extension
themselves if the app user is allowed to. If it isn't, they stop with a message that says to run
`CREATE EXTENSION vector;` as an `rds_superuser`, which is the step above.

Check it worked:

```sql
SELECT extversion FROM pg_extension WHERE extname = 'vector';   -- e.g. 0.8.0
```

### TLS

Use `sslmode: verify-full` with the AWS CA bundle:

```bash
curl -o global-bundle.pem https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem
kubectl -n devops-portal create configmap rds-ca --from-file=ca.pem=global-bundle.pem
```

### Helm values

```yaml
database:
  host: portal.xxxxxxxx.eu-west-1.rds.amazonaws.com
  port: 5432
  name: devops_portal
  user: portal_app
  passwordSecret: { name: devops-portal-db, key: password }
  sslmode: verify-full
  caBundle: { configMap: rds-ca, key: ca.pem }
  poolSize: 5          # per process: (2 x api replicas + agent replicas) x (poolSize + maxOverflow) <= max_connections
  maxOverflow: 10
  statementTimeoutMs: 30000
  directHost: ""       # see "RDS Proxy"
```

```bash
kubectl -n devops-portal create secret generic devops-portal-db --from-literal=password='...'
```

### RDS Proxy (optional)

RDS Proxy pools connections, but a connection that uses `LISTEN`/`NOTIFY` or session advisory locks
gets **pinned** to one backend for its lifetime. The portal has three such clients:

- each API replica's notification listener (the live bell, `LISTEN`);
- the background jobs loop in each api pod (or the `worker`, with
  `api.backgroundJobs.mode: separate`): advisory locks so only one runs each job pass;
- migrations (an advisory lock so replicas take turns).

So if `database.host` is a proxy endpoint, set `database.directHost` to the **instance (or
cluster writer) endpoint**: those three connect there directly, and only the API's ordinary
request traffic goes through the proxy. Without a proxy, leave `directHost` empty.

### Network path from on-prem

The cluster's pods must reach the RDS endpoint on 5432: Site-to-Site VPN or Direct Connect into the
VPC, a security group that allows 5432 from your on-prem pod/node CIDRs (or NAT egress IPs), and DNS
resolution of the `*.rds.amazonaws.com` name to the private IP (Route 53 Resolver inbound endpoint,
or a forwarder in your DNS). Test from a pod:

```bash
kubectl -n devops-portal run pgcheck --rm -it --image=postgres:16 -- \
  psql "host=<endpoint> dbname=devops_portal user=portal_app sslmode=verify-full sslrootcert=system"
```

### IAM database authentication (later)

Not built yet. Design: a `database.iamAuth: true` value would make each process generate an RDS
auth token (boto3 `generate_db_auth_token`, valid 15 minutes) as the password for every new
connection, through an asyncpg connection factory, with AWS credentials from a Secret or IAM Roles
Anywhere. Until then, use a password from a Secret and rotate it with Secrets Manager.

### Vector index

The memory table has one partial **HNSW** index (cosine) per embedding model and dimension,
created by the worker the first time it embeds with that model. To confirm the search uses it:

```sql
SET enable_seqscan = off;   -- only to prove the index is usable on a tiny table
EXPLAIN SELECT id FROM kb_entries
WHERE embedding_model = 'amazon.titan-embed-text-v2:0' AND embedding_dim = 1024
ORDER BY embedding::vector(1024) <=> '[...]' LIMIT 3;   -- expect "Index Scan using ix_kb_entries_hnsw_..."
```

---

## 2. Bedrock

### Model access

In the Bedrock console of the region you'll use, request access to:

- **Anthropic Claude Opus 5.5** (and the fallback model, e.g. Claude Opus 4.8);
- **Amazon Titan Text Embeddings V2** (`amazon.titan-embed-text-v2:0`, 256/512/1024 dimensions).

Cross-region inference profiles (`us.`/`eu.`/`global.` prefixes) also work as model ids.

### Through LiteLLM (recommended)

LiteLLM holds the AWS credentials; the portal only needs the proxy URL and a virtual key. Give the
proxy aliases for the chat model and the embedding model, then:

```yaml
connectors:
  - name: llm
    type: llm
    config:
      provider: litellm
      base_url: https://litellm.example.internal
      model: claude-opus-5-5          # proxy alias
      fallback_model: claude-opus-4-8
      effort: low
    secretRef: { name: devops-portal-llm, keys: { api_key: api-key } }
  - name: embeddings
    type: embeddings
    config:
      provider: litellm
      base_url: https://litellm.example.internal
      model: titan-embed-v2           # proxy alias for amazon.titan-embed-text-v2:0
      dimensions: 1024
    secretRef: { name: devops-portal-llm, keys: { api_key: api-key } }
```

### Bedrock directly

```yaml
connectors:
  - name: llm
    type: llm
    config: { provider: bedrock, model: anthropic.claude-opus-5-5, aws_region: eu-west-1 }
    secretRef:
      name: devops-portal-aws
      keys: { aws_access_key_id: access-key-id, aws_secret_access_key: secret-access-key }
  - name: embeddings
    type: embeddings
    config: { provider: bedrock, model: amazon.titan-embed-text-v2:0, dimensions: 1024, aws_region: eu-west-1 }
    secretRef:
      name: devops-portal-aws
      keys: { aws_access_key_id: access-key-id, aws_secret_access_key: secret-access-key }
```

### AWS credentials on-prem

There's no IRSA on an on-prem cluster. Options, best first:

1. **IAM Roles Anywhere**: an X.509 certificate from your PKI gets short-lived credentials through
   the `aws_signing_helper` credential process. Mount an AWS config with a `credential_process`
   profile and leave the connector's key fields empty (the SDKs use the default chain).
2. **An IAM user's access keys in a Secret** (`secretRef` above), rotated regularly.

Minimal IAM policy (direct Bedrock):

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
    "Resource": [
      "arn:aws:bedrock:*::foundation-model/anthropic.claude-*",
      "arn:aws:bedrock:*::foundation-model/amazon.titan-embed-text-v2:0",
      "arn:aws:bedrock:*:<account>:inference-profile/*"
    ]
  }]
}
```

### Check it

Admin → Connectors → **Test connection** on `llm` and `embeddings`. For a deeper check of a
LiteLLM proxy (tool use, streaming, effort, embeddings), set `PORTAL_LLM_*` for one run and use
`scripts/llm_smoke.py` (it reads those settings, not the connectors).

Changing the embedding model or its dimension re-embeds the memory automatically (the worker,
50 entries per pass) and builds a new index for it.
