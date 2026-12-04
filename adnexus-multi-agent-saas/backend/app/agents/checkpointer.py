import logging
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from app.core.config import settings

logger = logging.getLogger(__name__)


class CheckpointerManager:
    def __init__(self) -> None:
        self.pool: AsyncConnectionPool | None = None
        self.saver: AsyncPostgresSaver | None = None

    async def startup(self) -> AsyncPostgresSaver:
        if self.saver is not None:
            return self.saver
        # AsyncPostgresSaver.setup() 内部执行 CREATE INDEX CONCURRENTLY，必须开启 autocommit=True
        self.pool = AsyncConnectionPool(
            conninfo=settings.raw_pg_dsn,
            min_size=1,
            max_size=10,
            open=False,
            kwargs={
                "autocommit": True,
                "prepare_threshold": 0,
                "row_factory": dict_row,
            },
        )
        await self.pool.open()
        self.saver = AsyncPostgresSaver(self.pool)
        await self.saver.setup()
        logger.info("LangGraph AsyncPostgresSaver initialized cleanly.")
        return self.saver

    async def shutdown(self) -> None:
        if self.pool is not None:
            await self.pool.close()
            self.pool = None
            self.saver = None


checkpointer_manager = CheckpointerManager()
