# ElasticWatch

ElasticWatch is a Python-based, read-only operations dashboard for a self-managed Elasticsearch cluster. It provides cluster and node health, log analysis, index and shard visibility, alert rules, Prometheus metrics, and a browser dashboard without changing data in Elasticsearch.

> **Important:** ElasticWatch queries documents that already exist in Elasticsearch. It does not read RHEL log files directly. Use Filebeat (or Elastic Agent) on each Elasticsearch server when those server logs must be collected and indexed.

## What it provides

- Cluster health, version, node count, shards, pending tasks, allocation guidance, recoveries, backups, lifecycle, and hot-thread views.
- Per-node JVM heap, CPU, disk usage, roles, and capacity signals.
- Recent indexed logs, severity/service filters, saved investigations, error/warning summaries, and CSV export.
- Configurable alert rules for disk, JVM heap, error count, and non-green cluster health.
- Optional JSON webhook notifications for new or changed alert sets.
- Optional dashboard API-key protection and a Prometheus `/metrics` endpoint.
- Persistent alert-rule storage in Docker and Helm deployments.

## Architecture

```mermaid
flowchart LR
  subgraph RHEL["RHEL Elasticsearch cluster"]
    ES1["Elasticsearch node 1\nHTTPS :9200"]
    ES2["Elasticsearch node 2\nHTTPS :9200"]
    FB1["Filebeat / Elastic Agent\nnode 1"]
    FB2["Filebeat / Elastic Agent\nnode 2"]
    FB1 -->|"reads local ES logs"| ES1
    FB2 -->|"reads local ES logs"| ES2
  end

  EW["ElasticWatch\nPython + FastAPI"]
  UI["Browser dashboard"]
  PROM["Prometheus"]
  WEBHOOK["Teams / webhook receiver"]

  EW -->|"read-only HTTPS API\nELASTICSEARCH_URLS"| ES1
  EW -->|"read-only HTTPS API\nfailover"| ES2
  UI -->|"HTTPS"| EW
  PROM -->|"scrapes /metrics"| EW
  EW -->|"changed alerts"| WEBHOOK
```

## Log collection versus monitoring

| Need | Recommended component | Where it runs |
|---|---|---|
| Read and ship local Elasticsearch server, GC, audit, slow, or deprecation logs | Filebeat or Elastic Agent | Every RHEL Elasticsearch node |
| Store and search the collected logs | Elasticsearch | Elasticsearch cluster |
| View cluster health, capacity, indexed logs, and alerts | ElasticWatch | Docker, Kubernetes, or OpenShift |
| Scrape ElasticWatch operational metrics | Prometheus | Monitoring platform |

Install Filebeat on **both** Elasticsearch servers when collecting node-local logs. Configure it to send structured JSON logs to an Elasticsearch index or data stream, then configure ElasticWatch's `ELASTICSEARCH_INDEX` to match that destination.

## Prerequisites

- Docker and Docker Compose for local operation, or Kubernetes/OpenShift and Helm for cluster deployment.
- Network access from ElasticWatch to every configured Elasticsearch HTTPS endpoint (normally port `9200`).
- An Elasticsearch monitoring account with the minimum required permissions:
  - cluster: `monitor`
  - log index/data stream: `read`, `view_index_metadata`
- A timestamp field such as `@timestamp` in the selected log index.
- TLS certificates trusted by the ElasticWatch container. Keep TLS verification enabled in production.

Do not use the `elastic` administrator account.

## Configuration

Copy the example file:

```bash
cp .env.example .env
```

For a two-node cluster without a load balancer, configure both direct node URLs:

```env
APP_PORT=8091
ELASTICSEARCH_URLS=https://es-node-1.example.internal:9200,https://es-node-2.example.internal:9200
ELASTICSEARCH_INDEX=filebeat-*
ELASTICSEARCH_USERNAME=elasticwatch_reader
ELASTICSEARCH_PASSWORD=use-a-secret-manager-or-local-secret
ELASTICSEARCH_VERIFY_CERTS=true
DEMO_MODE=false
```

The Elasticsearch Python client maintains both URLs in its node pool and uses available nodes automatically. `ELASTICSEARCH_URL` remains supported only for a legacy single-node configuration. When `ELASTICSEARCH_URLS` is set, it takes precedence.

### Environment reference

| Variable | Required | Purpose |
|---|---:|---|
| `APP_PORT` | No | Local browser port; default `8091`. |
| `ELASTICSEARCH_URLS` | Yes for a cluster | Comma-separated direct HTTPS URLs for all reachable Elasticsearch nodes. |
| `ELASTICSEARCH_URL` | No | Legacy single-node alternative. |
| `ELASTICSEARCH_INDEX` | Yes | Index pattern/data stream to search, for example `filebeat-*` or `logs-*`. |
| `ELASTICSEARCH_USERNAME` / `ELASTICSEARCH_PASSWORD` | Usually | Read-only monitoring credentials. |
| `ELASTICSEARCH_CA_CERT` | Private CA only | CA bundle path **inside** the ElasticWatch container. |
| `ELASTICSEARCH_VERIFY_CERTS` | Yes | Keep `true` in production. |
| `DEMO_MODE` | Yes | Set `false` for real Elasticsearch data; `true` displays generated sample data. |
| `POLL_SECONDS` | No | Dashboard polling interval; default `5`. |
| `LOG_BATCH_SIZE` | No | Maximum new log documents retrieved per poll; default `100`. |
| `DASHBOARD_API_KEY` | Recommended | Protects `/api/*`; browser supplies it through `X-ElasticWatch-Key`. |
| `ALERT_WEBHOOK_URL` | Optional | HTTPS endpoint that receives changed alert sets as JSON. |
| `ERROR_ALERT_THRESHOLD` | No | Error-count alert threshold; default `10`. |
| `DISK_ALERT_PERCENT` | No | Disk alert threshold; default `85`. |
| `HEAP_ALERT_PERCENT` | No | JVM heap alert threshold; default `85`. |
| `ALERT_RULES_FILE` | No | Alert-rule storage path; default `/data/alert_rules.json`. |

### Private CA certificates

If Elasticsearch uses an internal certificate authority, provide the CA file inside the container and set its container path:

```env
ELASTICSEARCH_CA_CERT=/certs/elasticsearch-ca.crt
ELASTICSEARCH_VERIFY_CERTS=true
```

For local Docker Compose, add a read-only bind mount to `docker-compose.yml` or a `docker-compose.override.yml`:

```yaml
services:
  elasticwatch:
    volumes:
      - /secure/path/elasticsearch-ca.crt:/certs/elasticsearch-ca.crt:ro
```

For Kubernetes/OpenShift, mount the CA certificate from a Secret or ConfigMap at `/certs/elasticsearch-ca.crt`. The supplied Helm chart currently mounts persistent alert-rule data only; add this CA volume/mount to the deployment template before using a private CA in Helm.

## Run locally

1. Configure `.env` with real values and set `DEMO_MODE=false`.
2. Start the service:

   ```bash
   docker compose up --build -d
   ```

3. Open [http://localhost:8091](http://localhost:8091).
4. Confirm the service is running:

   ```bash
   curl http://localhost:8091/health
   ```

To stop the local service:

```bash
docker compose down
```

The Docker named volume `elasticwatch_data` preserves custom alert rules across container recreations.

## Filebeat on RHEL Elasticsearch nodes

Use the Elasticsearch Filebeat module or an equivalent Elastic Agent integration on every node. Prefer structured JSON logs where available. Example paths commonly include:

```text
/var/log/elasticsearch/*.json
/var/log/elasticsearch/*_server.json
/var/log/elasticsearch/*_audit.json
/var/log/elasticsearch/*_index_search_slowlog.json
/var/log/elasticsearch/*_index_indexing_slowlog.json
```

Filebeat sends logs into Elasticsearch; then set `ELASTICSEARCH_INDEX` to its configured destination. A separate monitoring Elasticsearch cluster is preferable for production observability, so monitoring data remains available when the production cluster is unhealthy.

## Dashboard and API

| Endpoint | Description |
|---|---|
| `/` | Browser dashboard. |
| `/health` | Liveness/readiness response for the ElasticWatch application. |
| `/api/overview` | Cluster, log, capacity, alerts, trends, and insights snapshot. |
| `/api/elasticsearch/nodes` | Per-node roles and resource details. |
| `/api/elasticsearch/indices` | Index document/storage details. |
| `/api/elasticsearch/shards` | Current shard placement. |
| `/api/elasticsearch/pending-tasks` | Pending cluster tasks. |
| `/api/elasticsearch/allocation-guidance` | Read-only allocation explanation. |
| `/api/elasticsearch/performance` | Performance indicators. |
| `/api/elasticsearch/lifecycle` | Index lifecycle information. |
| `/api/elasticsearch/backups` | Snapshot/back-up visibility. |
| `/api/elasticsearch/recoveries` | Recovery status. |
| `/api/elasticsearch/hot-threads` | Hot thread information. |
| `/api/alert-rules` | Read/write custom ElasticWatch alert-rule configuration. |
| `/metrics` | Prometheus metrics. |

When `DASHBOARD_API_KEY` is configured, all `/api/*` calls require this header:

```text
X-ElasticWatch-Key: your-dashboard-api-key
```

The dashboard prompts for the key and stores it only in the browser session.

## Alerts and notifications

Create alert rules from the **Alert rules** dashboard panel. Rules can monitor disk usage, JVM heap, error count, or a non-green cluster state. ElasticWatch sends a JSON request only when the alert set changes, avoiding repeated duplicate notifications.

Set `ALERT_WEBHOOK_URL` to a webhook receiver, Teams workflow, or alert-routing service. Native SMTP email delivery is not included; use an email-capable workflow/webhook service or add an SMTP integration when direct email is required.

## Deploy with Helm

The chart is located in `helm/elasticwatch`.

1. Create a namespace and secret. Do not commit real credentials.

   ```bash
   kubectl create namespace elasticwatch
   kubectl -n elasticwatch create secret generic elasticwatch-secrets \
     --from-literal=ELASTICSEARCH_USERNAME='elasticwatch_reader' \
     --from-literal=ELASTICSEARCH_PASSWORD='replace-with-secret' \
     --from-literal=DASHBOARD_API_KEY='replace-with-api-key' \
     --from-literal=ALERT_WEBHOOK_URL='https://your-webhook.example/elasticwatch'
   ```

2. Create a production values file, for example `values-production.yaml`:

   ```yaml
   image:
     repository: registry.example.com/observability/elasticwatch
     tag: "1.0.0"

   elasticsearch:
     url: "https://es-node-1.example.internal:9200,https://es-node-2.example.internal:9200"
     index: "filebeat-*"
     verifyCerts: true

   secrets:
     existingSecret: elasticwatch-secrets

   persistence:
     enabled: true
     size: 1Gi
     storageClass: ""
   ```

3. Validate and install:

   ```bash
   helm template elasticwatch helm/elasticwatch -n elasticwatch -f values-production.yaml
   helm upgrade --install elasticwatch helm/elasticwatch \
     --namespace elasticwatch --create-namespace \
     -f values-production.yaml
   ```

4. Verify:

   ```bash
   kubectl -n elasticwatch get pods,svc,pvc
   kubectl -n elasticwatch logs deployment/elasticwatch
   ```

The chart uses a `ClusterIP` service and persists alert rules in a PVC by default. Add an Ingress, OpenShift Route, or platform gateway for browser access over HTTPS.

## Security and production checklist

- [ ] Use real direct node URLs in `ELASTICSEARCH_URLS`; set `DEMO_MODE=false`.
- [ ] Use a dedicated least-privilege monitoring user; never use the Elasticsearch superuser.
- [ ] Keep TLS verification on and mount the internal CA where needed.
- [ ] Store passwords, API key, webhook URL, and certificates in a secret manager/Kubernetes Secret—not Git.
- [ ] Restrict network access so ElasticWatch can reach only approved Elasticsearch endpoints.
- [ ] Configure Filebeat/Elastic Agent on each RHEL node if node-local logs are required.
- [ ] Test dashboard/API-key access, alert delivery, PVC persistence, and Prometheus scraping.
- [ ] Test one-node unavailability and confirm ElasticWatch continues through the other node.
- [ ] Create a versioned image, deploy with production Helm values, and use a Git-based CI/CD pipeline.
- [ ] Add an HTTPS Ingress/Route and restrict browser access using your identity provider or network policy.

## Read-only guarantee

ElasticWatch never writes, deletes, reindexes, or changes Elasticsearch configuration. It uses read-only cluster and search APIs. Its only local write is the alert-rule file under `/data`.
