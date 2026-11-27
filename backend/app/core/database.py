from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from backend.app.core.config import settings


engine = create_async_engine(
    settings.database_url,
    echo=False,
    pool_pre_ping=True,
)


@event.listens_for(engine.sync_engine, "connect")
def configure_sqlite(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()

    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
    finally:
        cursor.close()


SessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db():
    async with SessionLocal() as session:
        yield session


async def check_database():
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))

        result = await connection.execute(
            text("SELECT sqlite_version()")
        )

        version = result.scalar_one()

        foreign_keys = await connection.execute(
            text("PRAGMA foreign_keys")
        )

        return {
            "status": "connected",
            "database": "SQLite",
            "version": version,
            "async_enabled": True,
            "foreign_keys_enabled": bool(
                foreign_keys.scalar_one()
            ),
        }


async def close_database():
    await engine.dispose()
