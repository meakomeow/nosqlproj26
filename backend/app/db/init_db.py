"""Create or update every MongoDB collection with its validator and indexes.

Safe to run any number of times: an existing collection gets the current validator
through ``collMod``, and ``create_indexes`` skips indexes that already exist.
"""

import logging

from pymongo.asynchronous.database import AsyncDatabase

from app.db.collections import ALL_COLLECTIONS

log = logging.getLogger(__name__)


async def init_mongo(db: AsyncDatabase) -> None:
    existing = set(await db.list_collection_names())
    for spec in ALL_COLLECTIONS:
        if spec.name in existing:
            await db.command(
                "collMod", spec.name, validator=spec.validator, validationLevel="strict", validationAction="error"
            )
        else:
            await db.create_collection(
                spec.name, validator=spec.validator, validationLevel="strict", validationAction="error"
            )
        if spec.indexes:
            await db[spec.name].create_indexes(spec.indexes)
    log.info("MongoDB collections ready: %s", ", ".join(s.name for s in ALL_COLLECTIONS))
