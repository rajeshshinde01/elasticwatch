from dataclasses import dataclass
import os


def _elasticsearch_urls() -> tuple[str, ...]:
    raw_urls = os.getenv("ELASTICSEARCH_URLS") or os.getenv(
        "ELASTICSEARCH_URL", "https://elasticsearch.example.internal:9200"
    )
    return tuple(url.strip() for url in raw_urls.split(",") if url.strip())


@dataclass(frozen=True)
class Settings:
    # Prefer ELASTICSEARCH_URLS for an Elasticsearch cluster. The legacy
    # ELASTICSEARCH_URL setting remains supported for a single node.
    elasticsearch_urls: tuple[str, ...] = _elasticsearch_urls()
    elasticsearch_index: str = os.getenv("ELASTICSEARCH_INDEX", "logs-*")
    elasticsearch_username: str | None = os.getenv("ELASTICSEARCH_USERNAME") or None
    elasticsearch_password: str | None = os.getenv("ELASTICSEARCH_PASSWORD") or None
    elasticsearch_ca_cert: str | None = os.getenv("ELASTICSEARCH_CA_CERT") or None
    elasticsearch_verify_certs: bool = os.getenv("ELASTICSEARCH_VERIFY_CERTS", "true").lower() == "true"
    poll_seconds: int = int(os.getenv("POLL_SECONDS", "5"))
    log_batch_size: int = int(os.getenv("LOG_BATCH_SIZE", "100"))
    demo_mode: bool = os.getenv("DEMO_MODE", "false").lower() == "true"
    dashboard_api_key: str | None = os.getenv("DASHBOARD_API_KEY") or None
    webhook_url: str | None = os.getenv("ALERT_WEBHOOK_URL") or None
    error_alert_threshold: int = int(os.getenv("ERROR_ALERT_THRESHOLD", "10"))
    disk_alert_percent: int = int(os.getenv("DISK_ALERT_PERCENT", "85"))
    heap_alert_percent: int = int(os.getenv("HEAP_ALERT_PERCENT", "85"))


settings = Settings()
