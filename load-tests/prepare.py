"""Fills the test city and prints sign-in tokens for k6. Runs inside the API container.

Real sign-ins check a password for about 0.1 seconds each on purpose, so 3,000 of them would
measure that and nothing else.
"""

import asyncio
import json
import os
import random

from app.core.config import get_settings
from app.identity.security import create_access_token
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

UNITS = 3200  # a little more than the SOS requests of the full test
CALLERS = 1000
MIDDLE = (26.91, 75.79)


async def main() -> None:
    if os.environ.get("LOAD_TEST") != "yes":
        raise SystemExit("This is not a load-test copy. Use load-tests/run.py")
    settings = get_settings()
    engine = create_async_engine(str(settings.database_url))
    place = random.Random(1)

    def tokens(ids: list[int]) -> list[str]:
        return [create_access_token(one, settings) for one in ids]

    async with engine.begin() as db:

        async def users(role: str, count: int) -> list[int]:
            made = await db.scalars(
                text("""INSERT INTO users (email, password_hash, role)
                        SELECT 'load-' || CAST(:role AS text) || n || '@example.com', 'none', :role
                        FROM generate_series(1, :count) n RETURNING id"""),
                {"role": role, "count": count},
            )
            return list(made)

        drivers = await users("driver", UNITS)
        units = [
            {
                "name": f"L-{n:04}",
                "equipment": "advanced" if n % 3 == 0 else "basic",
                "driver": driver,
                "latitude": MIDDLE[0] + place.uniform(-0.08, 0.08),
                "longitude": MIDDLE[1] + place.uniform(-0.08, 0.08),
            }
            for n, driver in enumerate(drivers)
        ]
        await db.execute(
            text("""INSERT INTO ambulances (registration, equipment, status, driver_id, latitude,
                                            longitude, last_seen_at)
                    VALUES (:name, :equipment, 'available', :driver, :latitude, :longitude,
                            now() + interval '30 seconds')"""),
            units,
        )
        await db.execute(text("UPDATE bed_inventory SET available = 100000"))
        callers = await users("caller", CALLERS)
        staff = await users("dispatcher", 5)
    async with engine.connect() as raw:
        db = await raw.execution_options(isolation_level="AUTOCOMMIT")
        await db.execute(text("ANALYZE"))
    await engine.dispose()
    places = [[unit["latitude"], unit["longitude"]] for unit in units]
    print(
        json.dumps(
            {
                "drivers": tokens(drivers),
                "places": places,
                "callers": tokens(callers),
                "staff": tokens(staff),
            }
        )
    )


asyncio.run(main())
