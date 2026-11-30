# Single-server on-premises reference

The [local Compose stack](../infra/compose/README.md) starts PostgreSQL, Neo4j and MinIO.
A one-shot service creates the `nodo-audio` bucket and installs a 30-day expiration rule.
All published ports bind to loopback. Compose does not start an API, worker, reverse proxy
or model runtime. The [desktop engine](DESKTOP.md) has its own local storage and runtime.

The sections below propose a single-host integration for a private beta. Connecting those
services to the application and exercising the deployment gates are outstanding work.
The [Azure architecture](AZURE-ARCHITECTURE.md) describes a separate deployment.

## Scope and workload

The proposed host would need these components and data ownership rules:

| Workload | Service | Role | Source of truth |
| --- | --- | --- | --- |
| HTTP API / web client | NODO API and web process | authentication, meetings, query, review and export | no durable state in the process |
| Relational data | PostgreSQL with pgvector | meetings, transcript versions, ACLs, claims and audit | yes |
| Graph projection | Neo4j Community | derived entities and relationships | no; rebuildable |
| Object storage | MinIO | audio chunks and exports, with encryption to configure and verify | audio and export originals |
| Background work | API worker/queue process | ingestion, extraction and projection updates | job retries must be idempotent |

The reference workload is a small private beta: up to 20 users, about six 45-minute meetings per
user per week, and one or two concurrent ingestion jobs. Increase resources or split the services
before accepting a larger or latency-sensitive workload.

## Hardware profiles

These are starting points to measure, not hard guarantees. Keep at least 30% free disk for temporary
uploads, database vacuum, model downloads and backups.

| Profile | CPU / RAM | Storage | Intended use |
| --- | --- | --- | --- |
| CPU-only | 8 vCPU / 32 GB | 1 TB SSD, encrypted | API, Compose services and small local models |
| GPU-assisted | 12 vCPU / 64 GB | 2 TB NVMe, encrypted | CPU services plus one local transcription/embedding model |
| Review/demo | 4 vCPU / 16 GB | 250 GB SSD | synthetic data and UI review only; no production recordings |

The host needs Docker Engine with Compose v2, a supported Linux kernel, a time-synchronised clock,
and a private DNS name. A GPU is optional; NODO must retain a deterministic CPU fallback. Do not
expose the Docker socket to the API or worker.

## Network and trust boundaries

```
browser/mobile --TLS--> reverse proxy --loopback--> API/web
                                   |               |
                                   |               +--> PostgreSQL (5432, private)
                                   |               +--> Neo4j (7687, private)
                                   |               +--> MinIO API (9000, private)
                                   |               +--> worker/queue (private)
operator ---------SSH/TLS----------+
```

Only the reverse proxy (normally 443) and an explicitly restricted SSH port should be reachable
from the LAN. PostgreSQL, Neo4j, MinIO, their consoles and worker endpoints stay on a private
Docker network. The checked-in Compose file binds development ports to `127.0.0.1`; preserve that
property when adapting it to a reverse proxy.

## Ports and storage

| Endpoint | Default port | Exposure | Data |
| --- | ---: | --- | --- |
| Reverse proxy / API | 443 | LAN or VPN only | no durable application state |
| PostgreSQL | 5432 | private | database volume and migrations |
| Neo4j Bolt / browser | 7687 / 7474 | private; browser console operator-only | graph projection |
| MinIO API / console | 9000 / 9001 | private; console operator-only | `nodo-audio` and exports |

Back up PostgreSQL and MinIO together. Neo4j is a derived projection and can be rebuilt from the
authoritative records; its backup is still useful for faster recovery. Backups must be encrypted,
tested with a restore, and retained according to the workspace policy. Never put secrets or real
recordings in `.env.example`, fixtures, logs or issue reports.

## Secrets and identity

Use a secret manager or root-owned environment file with mode `0600`. At minimum, provision:

- PostgreSQL and Neo4j credentials;
- MinIO root credentials, rotated after bootstrap;
- the API launch/loopback secret and, when enabled, the 32-byte voice ticket key;
- OIDC issuer, audience, allowed client ids and signing configuration for multi-user mode;
- model/provider keys only when a deliberately opted-in remote provider is used.

Local-first mode must not make outbound model calls implicitly. The API should fail closed when an
OIDC or storage secret is missing, and logs must contain correlation ids rather than transcript text,
audio, access tokens or model prompts.

## Proposed data flow and deletion acceptance test

Exercise this flow with synthetic data once the application is connected to the stores.
Record evidence at each step. Bucket expiration alone cannot verify workspace deletion.

1. A user authenticates and explicitly attests before recording.
2. The API creates the meeting and an upload session; audio is stored in MinIO in chunks.
3. A durable job references the object and workspace, never embedding audio or transcript text in a
   queue message.
4. The worker transcribes, extracts proposals and writes the authoritative transcript to PostgreSQL.
5. Search/graph projections are updated and may be rebuilt from PostgreSQL after a failure.
6. Query retrieval applies workspace/ACL filters before evidence reaches the model.
7. Export and deletion cascade through every store; the deletion check must prove the data is no
   longer retrievable.

## Validation and known limits

From the repository root, validate the reference stack without pulling images:

```bash
docker compose -f infra/compose/docker-compose.yml \
  --env-file infra/compose/.env.example config -q
```

Then start it only with test data, inspect health checks, and run the API test suite. This does not
prove production readiness, backup recovery, GPU performance, TLS configuration, OIDC federation,
or legal compliance. Those gates remain in [FIRST-DEPLOY.md](FIRST-DEPLOY.md),
[RUNBOOKS.md](RUNBOOKS.md), and [COMPLIANCE.md](COMPLIANCE.md).
