# C4 deployment — single-server on-premises

Status: reference architecture v1, 2 December 2026. Solid nodes are in the supported v1 boundary;
the dashed edge is reserved for a future authenticated LAN deployment.

```mermaid
C4Deployment
  title NODO AI — single-server on-premises deployment
  Deployment_Node(site, "Customer site", "Customer-controlled network and operations") {
    Deployment_Node(server, "NODO server", "One encrypted physical server") {
      Deployment_Node(loopback, "Loopback trust boundary", "127.0.0.1 only") {
        Container(browser, "Local web client", "Browser", "Interactive client on the server")
        Container(api, "NODO engine", "FastAPI and local worker", "API, jobs, retention and model scheduling")
      }
      Deployment_Node(data, "Encrypted data volume", "ACL: NODO service account") {
        ContainerDb(sqlite, "Operational store", "SQLite", "Meetings, graph, queue, indexes and audit")
        Container(blobs, "Blob directories", "Filesystem", "Audio, sources and exports")
      }
      Deployment_Node(models, "Read-only model volume", "Pinned checksummed artifacts") {
        Container(inference, "Local inference", "llama.cpp, ONNX, faster-whisper, sherpa-onnx", "No cloud inference")
      }
      Container(proxy, "Reverse proxy [reserved]", "TLS edge", "Disabled until remote auth and isolation ship")
      Container(ops, "Operations agent", "Host monitoring and backup", "Content-free metrics and encrypted copies")
    }
    Deployment_Node(backup, "Independent backup target", "Offline or immutable") {
      ContainerDb(copies, "Encrypted recovery points", "7 daily, 4 weekly, 12 monthly")
    }
  }

  Rel(browser, api, "Uses", "Loopback HTTP + ephemeral token")
  Rel(api, sqlite, "Reads and writes", "Local file I/O")
  Rel(api, blobs, "Reads and writes", "Local file I/O")
  Rel(api, inference, "Runs models", "Local process/IPC")
  Rel(ops, copies, "Copies stopped consistency set", "Encrypted transfer")
```

The engine, database and worker are one failure and consistency domain by design. There is no
east-west service traffic and no published database or inference port. The reverse proxy is shown
only to reserve the future TLS boundary; v1 firewall policy does not expose it or the engine.
