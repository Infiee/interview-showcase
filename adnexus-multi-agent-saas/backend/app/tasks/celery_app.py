from celery import Celery
from celery.schedules import crontab

from app.core.config import settings

celery_app = Celery(
    "adnexus",
    broker=settings.redis_celery_url,
    backend=settings.redis_celery_url,
    include=["app.tasks.jobs"],
)

celery_app.conf.update(
    timezone="Asia/Shanghai",
    enable_utc=True,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    beat_schedule={
        "hourly-ad-etl-sync": {
            "task": "app.tasks.jobs.pull_and_normalize_ad_stats_task",
            "schedule": crontab(minute=5),
        },
        "periodic-anomaly-monitor": {
            "task": "app.tasks.jobs.run_anomaly_inspection_task",
            "schedule": 180.0,
        },
        "daily-sop-renewal-scan": {
            "task": "app.tasks.jobs.scan_sop_and_renewal_task",
            "schedule": crontab(hour=9, minute=30),
        },
    },
)
