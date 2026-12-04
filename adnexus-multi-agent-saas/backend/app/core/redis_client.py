import json
from typing import Any

import redis
import redis.asyncio as aioredis

from app.core.config import settings

ORCHESTRATOR_STREAM_CHANNEL = "adnexus:orchestrator:events"
NOTIFICATION_STREAM_CHANNEL = "adnexus:notifications:events"

async_redis_client = aioredis.from_url(settings.redis_app_url, decode_responses=True)
sync_redis_client = redis.from_url(settings.redis_app_url, decode_responses=True)


async def publish_orchestrator_event(event_payload: dict[str, Any]) -> None:
    """发布多Agent调度事件到 Redis Pub/Sub 供前端 SSE 实时消费."""
    try:
        await async_redis_client.publish(
            ORCHESTRATOR_STREAM_CHANNEL,
            json.dumps(event_payload, ensure_ascii=False, default=str),
        )
    except Exception:
        # 事件推送降级容错，不阻断主业务流转
        pass


def publish_orchestrator_event_sync(event_payload: dict[str, Any]) -> None:
    """Celery 同步任务中发布调度事件."""
    try:
        sync_redis_client.publish(
            ORCHESTRATOR_STREAM_CHANNEL,
            json.dumps(event_payload, ensure_ascii=False, default=str),
        )
    except Exception:
        pass
