from __future__ import annotations

from pathlib import Path
import os

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, Gauge, generate_latest

from app.elasticsearch_monitor import ElasticsearchConnectionError, ElasticsearchMonitor
from app.alert_rules import AlertRuleStore
from app.settings import settings

ROOT = Path(__file__).resolve().parents[1]
monitor = ElasticsearchMonitor(settings)
rule_store = AlertRuleStore(Path(os.getenv("ALERT_RULES_FILE", "/data/alert_rules.json")))
app = FastAPI(title="ElasticWatch", version="1.0.0")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
CLUSTER_HEALTH = Gauge("elasticwatch_cluster_health", "Elasticsearch cluster health state", ["status"])
JVM_HEAP = Gauge("elasticwatch_jvm_heap_percent", "Average Elasticsearch JVM heap percent")
DISK_USAGE = Gauge("elasticwatch_disk_usage_percent", "Elasticsearch disk usage percent")
ERROR_LOGS = Gauge("elasticwatch_log_errors", "Error count in current monitoring window")


@app.middleware("http")
async def optional_api_key(request: Request, call_next):
    if settings.dashboard_api_key and request.url.path.startswith("/api") and request.headers.get("X-ElasticWatch-Key") != settings.dashboard_api_key:
        return JSONResponse(status_code=401, content={"detail": "Valid X-ElasticWatch-Key header required."})
    return await call_next(request)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "elasticwatch"}


@app.get("/api/overview")
def overview() -> dict:
    try:
        monitor.set_alert_rules(rule_store.load())
        payload = monitor.snapshot()
        CLUSTER_HEALTH.labels(status=payload["cluster"]["status"]).set(1)
        JVM_HEAP.set(payload["capacity"]["heap_percent"])
        DISK_USAGE.set(payload["capacity"]["disk_percent"])
        ERROR_LOGS.set(payload["summary"]["errors"])
        return payload
    except ElasticsearchConnectionError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@app.get("/api/alert-rules")
def get_alert_rules() -> list[dict]:
    return rule_store.load()


@app.put("/api/alert-rules")
def save_alert_rules(rules: list[dict]) -> list[dict]:
    allowed = {"disk_percent", "heap_percent", "error_count", "cluster_not_green"}
    if len(rules) > 20 or any(rule.get("condition") not in allowed for rule in rules):
        raise HTTPException(status_code=400, detail="Invalid alert rule.")
    return rule_store.save(rules)


@app.get("/api/elasticsearch/indices")
def indices() -> list[dict]:
    try:
        return monitor.index_details()
    except ElasticsearchConnectionError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@app.get("/api/elasticsearch/nodes")
def nodes() -> list[dict]:
    try:
        return monitor.node_details()
    except ElasticsearchConnectionError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@app.get("/api/elasticsearch/shards")
def shards() -> list[dict]:
    try:
        return monitor.shard_details()
    except ElasticsearchConnectionError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@app.get("/api/elasticsearch/pending-tasks")
def pending_tasks() -> list[dict]:
    try:
        return monitor.pending_task_details()
    except ElasticsearchConnectionError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@app.get("/api/elasticsearch/allocation-guidance")
def allocation_guidance() -> dict:
    return monitor.allocation_guidance()


@app.get("/api/elasticsearch/performance")
def performance() -> list[dict]:
    return monitor.performance_details()


@app.get("/api/elasticsearch/lifecycle")
def lifecycle() -> list[dict]:
    return monitor.lifecycle_details()


@app.get("/api/elasticsearch/backups")
def backups() -> list[dict]:
    return monitor.backup_details()


@app.get("/api/elasticsearch/recoveries")
def recoveries() -> list[dict]:
    return monitor.recovery_details()


@app.get("/api/elasticsearch/hot-threads")
def hot_threads() -> list[dict]:
    return monitor.hot_thread_details()


@app.get("/metrics")
def metrics():
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(ROOT / "static" / "index.html")
