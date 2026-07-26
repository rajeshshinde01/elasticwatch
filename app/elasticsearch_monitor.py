from __future__ import annotations

from collections import Counter, deque
from datetime import datetime, timezone
import json
from typing import Any
from urllib.request import Request, urlopen

from elasticsearch import Elasticsearch

from app.settings import Settings


class ElasticsearchConnectionError(RuntimeError):
    """Raised when live Elasticsearch telemetry cannot be read."""


class ElasticsearchMonitor:
    """Read-only Elasticsearch client for log monitoring and basic analysis."""

    def __init__(self, config: Settings) -> None:
        self.config = config
        self._recent: deque[dict[str, Any]] = deque(maxlen=500)
        self._checkpoint: str | None = None
        self._history: deque[dict[str, Any]] = deque(maxlen=720)
        self._demo_tick = 0
        self._last_alert_signature: str | None = None
        self._notification_status = "not configured"
        self._alert_rules: list[dict[str, Any]] = []

    def set_alert_rules(self, rules: list[dict[str, Any]]) -> None:
        self._alert_rules = rules

    def notify_alerts(self, alerts: list[dict[str, str]]) -> dict[str, str]:
        """Optionally deliver only newly changed alert sets to an outbound webhook."""
        if not self.config.webhook_url:
            self._notification_status = "not configured"
            return {"webhook_configured": False, "status": self._notification_status}
        signature = json.dumps(alerts, sort_keys=True)
        if not alerts:
            self._last_alert_signature = None
            self._notification_status = "no active alerts"
        elif signature != self._last_alert_signature:
            try:
                payload = json.dumps({"source": "ElasticWatch", "alerts": alerts}).encode()
                request = Request(self.config.webhook_url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
                with urlopen(request, timeout=5) as response:
                    response.read()
                self._last_alert_signature = signature
                self._notification_status = "last alert delivered"
            except Exception:
                self._notification_status = "delivery failed"
        else:
            self._notification_status = "no alert change"
        return {"webhook_configured": True, "status": self._notification_status}

    def client(self) -> Elasticsearch:
        kwargs: dict[str, Any] = {"verify_certs": self.config.elasticsearch_verify_certs, "request_timeout": 10}
        if self.config.elasticsearch_username and self.config.elasticsearch_password:
            kwargs["basic_auth"] = (self.config.elasticsearch_username, self.config.elasticsearch_password)
        if self.config.elasticsearch_ca_cert:
            kwargs["ca_certs"] = self.config.elasticsearch_ca_cert
        return Elasticsearch(list(self.config.elasticsearch_urls), **kwargs)

    def cluster_overview(self) -> dict[str, Any]:
        try:
            client = self.client()
            health = client.cluster.health()
            info = client.info()
            return {
                "cluster_name": health.get("cluster_name", "unknown"),
                "status": health.get("status", "unknown"),
                "nodes": health.get("number_of_nodes", 0),
                "active_shards": health.get("active_shards", 0),
                "unassigned_shards": health.get("unassigned_shards", 0),
                "version": info.get("version", {}).get("number", "unknown"),
                "index_pattern": self.config.elasticsearch_index,
            }
        except Exception as error:
            raise ElasticsearchConnectionError("Unable to connect to Elasticsearch. Check URL, network access, credentials, and TLS certificate settings.") from error

    def poll_logs(self) -> list[dict[str, Any]]:
        query: dict[str, Any] = {"match_all": {}}
        if self._checkpoint:
            query = {"range": {"@timestamp": {"gt": self._checkpoint}}}
        try:
            response = self.client().search(
                index=self.config.elasticsearch_index,
                query=query,
                sort=[{"@timestamp": {"order": "asc", "unmapped_type": "date"}}],
                size=self.config.log_batch_size,
                source=True,
            )
        except Exception as error:
            raise ElasticsearchConnectionError("Unable to read logs from Elasticsearch. Confirm that the monitoring user has read access to the configured index pattern.") from error
        records = []
        for hit in response.get("hits", {}).get("hits", []):
            source = hit.get("_source", {})
            timestamp = source.get("@timestamp") or source.get("timestamp") or datetime.now(timezone.utc).isoformat()
            record = {
                "id": hit.get("_id"),
                "timestamp": timestamp,
                "level": str(source.get("log", {}).get("level") or source.get("level") or source.get("log_level") or "info").lower(),
                "service": source.get("service", {}).get("name") or source.get("service_name") or source.get("host", {}).get("name") or "unknown",
                "message": source.get("message") or source.get("event", {}).get("original") or str(source),
                "host": source.get("host", {}).get("name") or source.get("host") or "unknown",
                "raw": source,
            }
            records.append(record)
            self._checkpoint = timestamp
        self._recent.extend(records)
        return records

    def snapshot(self) -> dict[str, Any]:
        if self.config.demo_mode:
            return self._demo_snapshot()
        cluster = self.cluster_overview()
        new_logs = self.poll_logs()
        recent = list(self._recent)
        levels = Counter(item["level"] for item in recent)
        error_count = sum(count for level, count in levels.items() if level in {"error", "fatal", "critical"})
        warning_count = sum(count for level, count in levels.items() if level in {"warn", "warning"})
        services = Counter(item["service"] for item in recent)
        capacity = self.capacity_metrics()
        self._history.append({"timestamp": datetime.now(timezone.utc).isoformat(), "errors": error_count, "logs": len(recent), "heap": capacity["heap_percent"], "disk": capacity["disk_percent"]})
        alerts = self.evaluate_alerts(cluster, capacity, error_count)
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "cluster": cluster,
            "summary": {"recent_logs": len(recent), "new_logs": len(new_logs), "errors": error_count, "warnings": warning_count, "services": len(services)},
            "logs": recent[-200:],
            "services": [{"name": name, "logs": count} for name, count in services.most_common(8)],
            "capacity": capacity,
            "trends": list(self._history)[-60:],
            "alerts": alerts,
            "insights": self.insights(cluster, capacity, error_count, warning_count, alerts),
            "notification": self.notify_alerts(alerts),
        }

    def capacity_metrics(self) -> dict[str, Any]:
        try:
            client = self.client()
            nodes = client.nodes.stats(metric="jvm,fs,os")
            node_values = list(nodes.get("nodes", {}).values())
            heap = [item.get("jvm", {}).get("mem", {}).get("heap_used_percent", 0) for item in node_values]
            disk_total = sum(item.get("fs", {}).get("total", {}).get("total_in_bytes", 0) for item in node_values)
            disk_available = sum(item.get("fs", {}).get("total", {}).get("available_in_bytes", 0) for item in node_values)
            return {"heap_percent": round(sum(heap) / max(len(heap), 1), 1), "disk_percent": round((1 - disk_available / max(disk_total, 1)) * 100, 1), "disk_total_gib": round(disk_total / 1024**3, 1), "disk_available_gib": round(disk_available / 1024**3, 1), "node_cpu_percent": round(sum(item.get("os", {}).get("cpu", {}).get("percent", 0) for item in node_values) / max(len(node_values), 1), 1)}
        except Exception as error:
            raise ElasticsearchConnectionError("Unable to read Elasticsearch node JVM, CPU, or disk metrics.") from error

    def node_details(self) -> list[dict[str, Any]]:
        """Return read-only per-node capacity and role information."""
        if self.config.demo_mode:
            return [
                {"name": "rhel-es-01", "roles": "master, data, ingest", "heap_percent": 68, "cpu_percent": 42, "disk_percent": 90, "status": "warning"},
                {"name": "rhel-es-02", "roles": "data, ingest", "heap_percent": 63, "cpu_percent": 31, "disk_percent": 88, "status": "healthy"},
                {"name": "rhel-es-03", "roles": "data, ingest", "heap_percent": 65, "cpu_percent": 35, "disk_percent": 91, "status": "critical"},
            ]
        try:
            client = self.client()
            stats = client.nodes.stats(metric="jvm,fs,os")
            node_info = client.nodes.info(metric="roles")
            details = []
            for node_id, value in stats.get("nodes", {}).items():
                total = value.get("fs", {}).get("total", {})
                total_bytes, available_bytes = total.get("total_in_bytes", 0), total.get("available_in_bytes", 0)
                disk = round((1 - available_bytes / max(total_bytes, 1)) * 100, 1)
                heap = value.get("jvm", {}).get("mem", {}).get("heap_used_percent", 0)
                cpu = value.get("os", {}).get("cpu", {}).get("percent", 0)
                roles = node_info.get("nodes", {}).get(node_id, {}).get("roles", [])
                details.append({
                    "name": value.get("name", node_id),
                    "roles": ", ".join(roles) or "coordinating",
                    "heap_percent": heap,
                    "cpu_percent": cpu,
                    "disk_percent": disk,
                    "status": "critical" if disk >= self.config.disk_alert_percent else "warning" if heap >= self.config.heap_alert_percent else "healthy",
                })
            return sorted(details, key=lambda item: (item["status"] != "critical", -item["disk_percent"]))
        except Exception as error:
            raise ElasticsearchConnectionError("Unable to read node-level statistics. Confirm the monitoring account has cluster monitor permission.") from error

    def allocation_guidance(self) -> dict[str, Any]:
        """Return a safe explanation only when a shard is not assigned."""
        if self.config.demo_mode:
            return {"available": True, "summary": "One replica is unassigned because disk watermarks prevent allocation to the current node set.", "suggestion": "Free disk capacity or add a data node before retrying allocation."}
        try:
            explanation = self.client().cluster.allocation_explain()
            return {
                "available": True,
                "summary": explanation.get("allocate_explanation", "Elasticsearch returned an allocation explanation."),
                "suggestion": explanation.get("can_allocate", "Review allocation deciders and node disk watermarks."),
            }
        except Exception:
            return {"available": False, "summary": "No unassigned shard currently requires an allocation explanation.", "suggestion": "Cluster allocation is currently stable."}

    def index_details(self) -> list[dict[str, Any]]:
        """Return read-only index document and storage statistics."""
        if self.config.demo_mode:
            return [
                {"index": "logs-mindspark-2026.07.24", "documents": 128492, "store_size": "1.8gb", "health": "yellow"},
                {"index": "metrics-mindspark-2026.07.24", "documents": 48910, "store_size": "624mb", "health": "green"},
            ]
        try:
            stats = self.client().indices.stats(index=self.config.elasticsearch_index, metric="docs,store")
            health_rows = self.client().cat.indices(index=self.config.elasticsearch_index, format="json")
            health_by_index = {row.get("index"): row.get("health", "unknown") for row in health_rows}
            return sorted(
                [
                    {
                        "index": name,
                        "documents": value.get("total", {}).get("docs", {}).get("count", 0),
                        "store_size": value.get("total", {}).get("store", {}).get("size_in_bytes", 0),
                        "health": health_by_index.get(name, "unknown"),
                    }
                    for name, value in stats.get("indices", {}).items()
                ],
                key=lambda item: item["documents"],
                reverse=True,
            )[:50]
        except Exception as error:
            raise ElasticsearchConnectionError("Unable to read index statistics. Confirm read and monitor permissions for the configured index pattern.") from error

    def shard_details(self) -> list[dict[str, Any]]:
        """Return a small read-only view of current shard placement."""
        if self.config.demo_mode:
            return [
                {"index": "logs-mindspark-2026.07.24", "shard": "0", "type": "p", "state": "STARTED", "node": "rhel-es-01"},
                {"index": "logs-mindspark-2026.07.24", "shard": "0", "type": "r", "state": "STARTED", "node": "rhel-es-02"},
                {"index": "metrics-mindspark-2026.07.24", "shard": "0", "type": "p", "state": "STARTED", "node": "rhel-es-03"},
            ]
        try:
            rows = self.client().cat.shards(index=self.config.elasticsearch_index, format="json")
            return [
                {"index": row.get("index", "unknown"), "shard": row.get("shard", "?"), "type": row.get("prirep", "?"), "state": row.get("state", "unknown"), "node": row.get("node", "unassigned")}
                for row in rows[:100]
            ]
        except Exception as error:
            raise ElasticsearchConnectionError("Unable to read shard allocation. Confirm the monitoring account has cluster monitor permission.") from error

    def pending_task_details(self) -> list[dict[str, Any]]:
        """Return read-only cluster pending tasks."""
        if self.config.demo_mode:
            return [{"priority": "HIGH", "source": "create-index [logs-mindspark-2026.07.24]", "queue_time_ms": 142}]
        try:
            tasks = self.client().cluster.pending_tasks().get("tasks", [])
            return [
                {
                    "priority": task.get("priority", "unknown"),
                    "source": task.get("source", "unknown"),
                    "queue_time_ms": task.get("time_in_queue_millis", 0),
                }
                for task in tasks[:50]
            ]
        except Exception as error:
            raise ElasticsearchConnectionError("Unable to read pending cluster tasks. Confirm the monitoring account has cluster monitor permission.") from error

    def performance_details(self) -> list[dict[str, Any]]:
        """Read-only performance and saturation signals aggregated across nodes."""
        if self.config.demo_mode:
            return [
                {"signal": "Thread-pool queued tasks", "value": 4, "status": "warning"},
                {"signal": "Thread-pool rejected tasks", "value": 0, "status": "healthy"},
                {"signal": "Indexing pressure", "value": "42%", "status": "healthy"},
                {"signal": "Circuit-breaker trips", "value": 0, "status": "healthy"},
                {"signal": "JVM GC time", "value": "184 ms", "status": "healthy"},
            ]
        try:
            nodes = self.client().nodes.stats(metric="jvm,thread_pool,breaker,indexing_pressure,indices,ingest")
            values = list(nodes.get("nodes", {}).values())
            queues = sum(sum(pool.get("queue", 0) for pool in item.get("thread_pool", {}).values()) for item in values)
            rejected = sum(sum(pool.get("rejected", 0) for pool in item.get("thread_pool", {}).values()) for item in values)
            breakers = sum(sum(breaker.get("tripped", 0) for breaker in item.get("breakers", {}).values()) for item in values)
            gc = sum(sum(collector.get("collection_time_in_millis", 0) for collector in item.get("jvm", {}).get("gc", {}).get("collectors", {}).values()) for item in values)
            pressure = []
            for item in values:
                memory = item.get("indexing_pressure", {}).get("memory", {})
                limit = memory.get("limit_in_bytes", 0)
                current = memory.get("current", {}).get("combined_coordinating_and_primary_in_bytes", 0)
                if limit:
                    pressure.append(current / limit * 100)
            return [
                {"signal": "Thread-pool queued tasks", "value": queues, "status": "warning" if queues else "healthy"},
                {"signal": "Thread-pool rejected tasks", "value": rejected, "status": "critical" if rejected else "healthy"},
                {"signal": "Indexing pressure", "value": f"{round(sum(pressure) / max(len(pressure), 1), 1)}%", "status": "warning" if any(item > 75 for item in pressure) else "healthy"},
                {"signal": "Circuit-breaker trips", "value": breakers, "status": "critical" if breakers else "healthy"},
                {"signal": "JVM GC time", "value": f"{gc} ms", "status": "healthy"},
            ]
        except Exception as error:
            raise ElasticsearchConnectionError("Unable to read Elasticsearch performance metrics. Confirm cluster monitor permission.") from error

    def lifecycle_details(self) -> list[dict[str, Any]]:
        if self.config.demo_mode:
            return [{"index": "logs-mindspark-2026.07.24", "managed": True, "phase": "hot", "action": "rollover", "step": "check-rollover-ready", "status": "healthy"}]
        try:
            response = self.client().ilm.explain_lifecycle(index=self.config.elasticsearch_index)
            return [{"index": name, "managed": item.get("managed", False), "phase": item.get("phase", "-"), "action": item.get("action", "-"), "step": item.get("step", "-"), "status": "warning" if item.get("step_info") else "healthy"} for name, item in response.get("indices", {}).items()]
        except Exception as error:
            raise ElasticsearchConnectionError("Unable to read index lifecycle status. Confirm monitor access to the configured indices.") from error

    def backup_details(self) -> list[dict[str, Any]]:
        if self.config.demo_mode:
            return [{"service": "Snapshot Lifecycle Management", "status": "RUNNING", "snapshots_taken": 12, "snapshots_failed": 0}]
        try:
            client = self.client()
            status = client.slm.get_status().get("operation_mode", "unknown")
            stats = client.slm.get_stats()
            return [{"service": "Snapshot Lifecycle Management", "status": status, "snapshots_taken": stats.get("stats", {}).get("total_snapshots_taken", 0), "snapshots_failed": stats.get("stats", {}).get("total_snapshots_failed", 0)}]
        except Exception as error:
            raise ElasticsearchConnectionError("Unable to read snapshot lifecycle status. Confirm monitor_snapshot permission.") from error

    def recovery_details(self) -> list[dict[str, Any]]:
        if self.config.demo_mode:
            return [{"index": "logs-mindspark-2026.07.24", "shard": "0", "stage": "DONE", "source_node": "rhel-es-01", "target_node": "rhel-es-02"}]
        try:
            response = self.client().indices.recovery(index=self.config.elasticsearch_index, active_only=True)
            rows = []
            for index, value in response.items():
                for shard in value.get("shards", []):
                    rows.append({"index": index, "shard": shard.get("id", "?"), "stage": shard.get("stage", "unknown"), "source_node": shard.get("source", {}).get("name", "-"), "target_node": shard.get("target", {}).get("name", "-")})
            return rows
        except Exception as error:
            raise ElasticsearchConnectionError("Unable to read shard recovery status. Confirm monitor access to the configured indices.") from error

    def hot_thread_details(self) -> list[dict[str, str]]:
        if self.config.demo_mode:
            return [{"diagnostic": "Demo: no hot threads detected. In production this runs a short CPU hot-thread snapshot on demand."}]
        try:
            result = self.client().nodes.hot_threads(threads=3, type="cpu", interval="500ms")
            return [{"diagnostic": str(result)[:6000]}]
        except Exception as error:
            raise ElasticsearchConnectionError("Unable to collect hot-thread diagnostics. Confirm cluster monitor permission.") from error

    def evaluate_alerts(self, cluster: dict[str, Any], capacity: dict[str, Any], errors: int) -> list[dict[str, str]]:
        alerts = []
        if cluster["status"] in {"red", "yellow"}:
            alerts.append({"severity": "critical" if cluster["status"] == "red" else "warning", "title": f"Cluster status is {cluster['status']}", "detail": f"{cluster['unassigned_shards']} shard(s) are unassigned."})
        if capacity["disk_percent"] >= self.config.disk_alert_percent:
            alerts.append({"severity": "critical", "title": "Disk capacity threshold reached", "detail": f"Disk usage is {capacity['disk_percent']}%."})
        if capacity["heap_percent"] >= self.config.heap_alert_percent:
            alerts.append({"severity": "warning", "title": "JVM heap threshold reached", "detail": f"Average JVM heap is {capacity['heap_percent']}%."})
        if errors >= self.config.error_alert_threshold:
            alerts.append({"severity": "warning", "title": "Error volume threshold reached", "detail": f"{errors} errors in the monitored log window."})
        values = {"disk_percent": capacity["disk_percent"], "heap_percent": capacity["heap_percent"], "error_count": errors}
        labels = {"disk_percent": "Disk usage", "heap_percent": "JVM heap", "error_count": "Error count"}
        for rule in self._alert_rules:
            if not rule.get("enabled", True):
                continue
            condition = rule.get("condition")
            if condition == "cluster_not_green":
                matched, value = cluster["status"] != "green", cluster["status"]
            else:
                value = values.get(condition)
                matched = value is not None and float(value) >= float(rule.get("threshold", 0))
            if matched:
                title = rule.get("name") or labels.get(condition, "Custom alert")
                alerts.append({"severity": rule.get("severity", "warning"), "title": title, "detail": f"Rule triggered: {labels.get(condition, 'Cluster status')} is {value}."})
        return alerts

    @staticmethod
    def insights(cluster: dict[str, Any], capacity: dict[str, Any], errors: int, warnings: int, alerts: list[dict[str, str]]) -> list[str]:
        insights = [f"Cluster health is {cluster['status']} across {cluster['nodes']} node(s)."]
        if alerts: insights.append(f"{len(alerts)} alert condition(s) need review; start with the highest severity.")
        if errors: insights.append(f"The current log window contains {errors} errors and {warnings} warnings.")
        if capacity["disk_percent"] < 80 and capacity["heap_percent"] < 80: insights.append("JVM heap and disk capacity are currently within the configured safe range.")
        return insights

    def _demo_snapshot(self) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        self._demo_tick += 1
        rows = [
            ("info", "mindspark-frontend", "GET /dashboard completed with status 200", "web-01"),
            ("info", "mindspark-backend", "Customer insights request completed in 184 ms", "api-01"),
            ("warning", "mindspark-backend", "Slow downstream response: payment-profile service took 912 ms", "api-01"),
            ("error", "mindspark-backend", "Database query retry after connection pool timeout", "api-02"),
            ("info", "mindspark-postgres", "Checkpoint completed successfully", "db-01"),
            ("warning", "mindspark-postgres", "Connection count reached 78 percent of configured limit", "db-01"),
            ("error", "mindspark-auth", "Authentication rejected for invalid access token", "auth-01"),
            ("critical", "mindspark-postgres", "Disk usage alert: data volume is above 90 percent", "db-01"),
            ("info", "mindspark-frontend", "GET /financial-dna completed with status 200", "web-02"),
            ("warning", "mindspark-backend", "External AI provider request nearing timeout threshold", "api-02"),
        ]
        logs = [
            {"id": f"demo-{index}", "timestamp": (now.replace(microsecond=0)).isoformat(), "level": level, "service": service, "message": message, "host": host, "raw": {}}
            for index, (level, service, message, host) in enumerate(rows, start=1)
        ]
        services = Counter(item["service"] for item in logs)
        if not self._history:
            for offset in range(30, 0, -1):
                self._history.append({"timestamp": now.isoformat(), "errors": 1 + offset % 4, "logs": 8 + offset % 7, "heap": 59 + offset % 9, "disk": 87 + offset % 4})
        capacity = {"heap_percent": float(64 + self._demo_tick % 7), "disk_percent": float(89 + self._demo_tick % 3), "disk_total_gib": 1200.0, "disk_available_gib": 108.0, "node_cpu_percent": float(34 + self._demo_tick % 13)}
        self._history.append({"timestamp": now.isoformat(), "errors": 3, "logs": len(logs), "heap": capacity["heap_percent"], "disk": capacity["disk_percent"]})
        cluster = {"cluster_name": "rhel-elasticsearch-demo", "status": "yellow", "nodes": 3, "active_shards": 24, "unassigned_shards": 1, "version": "8.x", "index_pattern": "logs-mindspark-*"}
        alerts = self.evaluate_alerts(cluster, capacity, 3)
        return {
            "generated_at": now.isoformat(),
            "demo_mode": True,
            "cluster": cluster,
            "summary": {"recent_logs": len(logs), "new_logs": 2, "errors": 3, "warnings": 3, "services": len(services)},
            "logs": logs,
            "services": [{"name": name, "logs": count} for name, count in services.most_common(8)],
            "capacity": capacity,
            "trends": list(self._history)[-60:],
            "alerts": alerts,
            "insights": self.insights(cluster, capacity, 3, 3, alerts),
            "notification": self.notify_alerts(alerts),
        }
