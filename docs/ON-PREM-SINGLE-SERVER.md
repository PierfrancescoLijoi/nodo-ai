# NODO AI — single-server on-premises architecture

Status: reference architecture v1, 2 December 2026. This document defines the first supported
on-premises topology and the gates an installation must pass. It does not claim that the later
multi-node or Kubernetes topologies are implemented.

## 1. Supported boundary

The v1 deployment is one physical server, one NODO engine and one workspace. It uses the existing
`local` backend: SQLite, the local filesystem, ONNX embeddings, faster-whisper, sherpa-onnx and a
llama.cpp model. It has no mandatory public-cloud dependency and keeps meeting audio, transcripts,
embeddings and model inference on the server.

The currently supported client is an interactive session on that server (local console or an
administrator-controlled remote desktop). The engine binds to `127.0.0.1`; this is a deliberate
security boundary enforced by `Settings._validate_local`. Publishing it to a LAN, adding multiple
workspaces or replacing the local token with organization OIDC is **not** part of v1. A reverse
proxy is reserved in the topology, but must not be enabled until those application capabilities are
implemented and threat-modelled. SSH port forwarding is acceptable for an administrator performing
maintenance; it is not an end-user access design.

## 2. Deployment view

The versioned deployment diagram is [c4-deployment-on-prem.md](architecture/c4-deployment-on-prem.md).

| Layer | v1 component | Boundary and responsibility |
|---|---|---|
| Client | NODO web UI served by the engine | Loopback only; local bearer token generated for the session |
| Application | One API process plus its in-process worker | Owns ingestion, retention, search, graph and model scheduling |
| Durable data | `nodo.db`, `audio/`, source blobs and exports | One dedicated encrypted data volume; backed up as one consistency set |
| Models | Pinned files under the models directory | Read-only to the service account; hashes verified during installation |
| Inference | llama.cpp, ONNX Runtime, faster-whisper, sherpa-onnx | No outbound inference; GPU access is serialized by the engine |
| Edge | Reserved reverse-proxy/TLS port | Disabled in v1; future LAN access terminates TLS here, never at the engine |
| Operations | OS logs, health probes, backup agent | Local by default; optional on-prem monitoring receives no meeting content |

### Data flow and network boundary

1. The local browser calls the engine over loopback HTTP and sends its per-start token.
2. Uploads are written to the data volume; a SQLite job claim drives local speech, diarization,
   indexing and extraction.
3. Model runtimes read only the model volume. They do not receive network credentials.
4. Answers read SQLite indexes and local blobs and return citations to the loopback client.
5. The backup job stops the engine or uses SQLite online backup, snapshots the entire consistency
   set, encrypts it, then copies it to storage outside the server.

Default-deny host firewall rules permit established outbound traffic for controlled updates and
backup transfer only. In an air-gapped installation, updates and model bundles enter through the
offline promotion procedure described below. No database or model-runtime port is published.

## 3. Hardware profiles and measurable load

These are admission limits, not marketing estimates. The reference measurement was Windows 11,
Ryzen 7 8845HS (8 cores), 31 GB RAM and RTX 4050 6 GB. One 60-minute recording reached review in
about 15 minutes; warm query p95 was 1.67–1.93 seconds. The evidence and important quality caveats
are in [LOCAL-PERFORMANCE-SCORECARD.md](LOCAL-PERFORMANCE-SCORECARD.md).

| Profile | Minimum hardware | Admitted workload | Measurable acceptance gate |
|---|---|---|---|
| CPU | 8 physical cores, 32 GB RAM, 250 GB NVMe | One active user; one processing job; up to 4 recorded hours/day | One audio hour processes in <= 30 min; warm query p95 <= 5 s; disk stays < 80% |
| GPU | 8 physical cores, 32 GB RAM, NVIDIA GPU with 6 GB VRAM, 500 GB NVMe | One active user; one processing job; up to 12 recorded hours/day | One audio hour processes in <= 20 min; warm query p95 <= 5 s; peak VRAM <= 5 GB |
| Large GPU | 16 physical cores, 64 GB RAM, NVIDIA GPU with 12 GB VRAM, 1 TB NVMe | One workspace; two queued recordings; up to 24 recorded hours/day | Same latency gates plus an 8-hour soak with < 0.1% failed jobs |

Capacity is constrained by the single engine and consistency boundary, not just hardware. The large
profile does not authorize multiple API replicas. Operators must run the benchmark on the exact
server and models before go-live; a profile passes only when every stated gate passes three times
and the slowest result is recorded.

Storage planning uses `daily recorded hours × retained days × 150 MB` for compressed source audio,
then adds 2× headroom for imports, indexes, exports and backup staging. Provision at least 250 GB
even when the formula is smaller. Alert at 70%, stop new imports at 85%, and retain enough free
space for one database copy and one upgrade rollback.

## 4. Installation

1. Install a supported Windows release, current GPU driver if applicable, full-disk encryption,
   automatic security updates, accurate time sync and a dedicated non-administrator service user.
2. Download a signed NODO installer and model bundle on a connected staging machine. Verify the
   release checksum and the pinned model hashes before transfer. Air-gapped sites transfer both on
   approved encrypted media and record the hashes in the change ticket.
3. Install with `tools/package/install.ps1`; place data and models on separate ACL-protected
   directories where practical. The service identity gets modify access to data and read access to
   models; interactive users get neither.
4. Keep the engine on loopback. Permit no inbound firewall port for NODO v1. Do not expose the
   local token, SQLite file or model server through a proxy or file share.
5. Start NODO, open `/healthz`, import a non-sensitive fixture, process it, ask a cited question,
   export it and delete it. Confirm the retention sweep and audit events.
6. Run the selected hardware gate three times and save the results with the installed version,
   model hashes, driver version and server inventory.

## 5. Secrets and security assumptions

- BitLocker or equivalent full-disk encryption is mandatory; backup encryption uses a different
  key held outside the server. Recovery keys must be escrowed and recovery tested.
- The local token is ephemeral and at least 32 characters. It is never written to logs, scripts,
  monitoring labels or backup metadata.
- The attestation HMAC key is random, at least 32 characters and supplied by the protected service
  environment. Model bundles and releases are allow-listed by checksum.
- The service user has no interactive login and no administrator rights. Operators use named
  accounts and elevation; antivirus exclusions, if unavoidable for models, are path-specific.
- Meeting data is trusted-sensitive input. Document parsers remain sandboxed with size, expansion,
  memory and time limits. Imported files are never executed.
- Optional monitoring exports availability, duration, queue depth, disk and error counters only.
  Transcript text, questions, filenames, tokens and model prompts are prohibited telemetry.

Residual risks: one server is one failure and maintenance domain; the local bearer token is not
organization identity; SQLite and the local worker do not provide horizontal concurrency; GPU
drivers and model runtimes expand the trusted computing base; physical compromise can expose data
after an operator unlocks the disk. Those risks require explicit acceptance for v1.

## 6. Backup and restore

### Backup

The recovery objectives are RPO 24 hours and RTO 4 hours for v1. Run a daily encrypted backup and
keep 7 daily, 4 weekly and 12 monthly recovery points. At least one copy is offline or immutable.

1. Reject new work and wait for the queue to become idle.
2. Stop the NODO engine. This is the simple, supported consistency mechanism for v1.
3. Copy the complete data directory, including `nodo.db`, blobs, audio, exports and the engine
   metadata. Record release version, model manifest and SHA-256 manifest beside the backup.
4. Encrypt the archive with the site backup system and copy it off-host.
5. Restart the engine, check `/healthz`, and alert if the entire pause exceeds 15 minutes.

Never copy a live SQLite file with an ordinary filesystem copy. An enterprise backup agent may use
SQLite online backup or a volume snapshot only after its restore has passed the same validation.

### Restore rehearsal

Quarterly, on a clean spare machine: verify the encrypted archive, install the recorded NODO
version and models, restore into an empty data directory, validate the manifest, start the engine,
open three meetings, run three cited questions and export one meeting. Record achieved RPO/RTO and
erase the rehearsal machine. A backup is not considered successful until this rehearsal passes.

## 7. Upgrade and rollback

1. Read release notes and confirm OS, GPU driver, data-format and model compatibility.
2. Complete a restore rehearsal for the latest backup. Stop ingestion and drain the queue.
3. Stop NODO and take a pre-upgrade backup. Preserve the previous installer and model manifest.
4. Install the new version, start it and pass health, import, process, query, export and deletion
   smoke tests. Observe one normal workload before closing the change.
5. If a gate fails, stop immediately. Reinstall the previous version and restore the pre-upgrade
   backup into an empty data directory. Never run an older binary against a database already
   migrated by a newer release unless that release explicitly documents backward compatibility.

Monthly OS and driver patches follow the same drain, backup, smoke-test and rollback sequence.

## 8. Observability and operational gates

Collect service availability, request/error counts, processing duration, queue age, retention run
status, CPU/RAM/VRAM, disk usage, backup age and backup result. Page an operator when health fails
for 5 minutes, disk exceeds 70%, the oldest job exceeds 30 minutes, no successful backup exists for
26 hours, or retention has not succeeded for 2 hours.

Before production data, all of these must be true:

- installation and three capacity runs pass on the target hardware;
- inbound NODO ports are closed and loopback binding is verified from another LAN host;
- secrets are absent from logs and the backup/restore rehearsal meets RPO/RTO;
- disk encryption and recovery-key escrow are verified;
- retention, export and deletion work on a disposable recording;
- quality limitations in the local scorecard are accepted by the data owner;
- an owner, maintenance window, incident path and physical-access list are recorded.

## 9. Evolution

Issue #58 adds air-gapped high availability and issue #59 adds Kubernetes/Helm. Neither may weaken
the v1 data boundary. Remote multiuser access first requires an explicit self-hosted auth mode,
workspace isolation tests, HTTPS origin handling, durable connector secrets and a supported reverse
proxy configuration. Until those gates exist, the proxy box in the diagram remains disabled.
