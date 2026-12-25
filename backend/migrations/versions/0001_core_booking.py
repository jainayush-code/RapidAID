"""Tables for accounts, units, hospitals, incidents and bookings.

Written as SQL because the important parts (partial unique indexes, generated
locations, append-only triggers) are PostgreSQL features worth reading directly.
"""

from alembic import op

revision = "0001"
down_revision = None

LOCATION = """
    latitude double precision {null} CHECK (latitude BETWEEN -90 AND 90),
    longitude double precision {null} CHECK (longitude BETWEEN -180 AND 180),
    location geography(Point, 4326) GENERATED ALWAYS AS
        (ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)::geography) STORED
"""
BED_TYPE = "bed_type text NOT NULL CHECK (bed_type IN ('general', 'trauma', 'icu'))"
ID = "id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY"

UPGRADE = [
    "CREATE EXTENSION IF NOT EXISTS postgis",
    f"""CREATE TABLE hospitals (
        {ID},
        name text NOT NULL UNIQUE,
        specialties text[] NOT NULL DEFAULT '{{}}',
        {LOCATION.format(null="NOT NULL")}
    )""",
    "CREATE INDEX hospitals_location ON hospitals USING gist (location)",
    f"""CREATE TABLE bed_inventory (
        hospital_id bigint NOT NULL REFERENCES hospitals,
        {BED_TYPE},
        available integer NOT NULL CHECK (available >= 0),
        PRIMARY KEY (hospital_id, bed_type)
    )""",
    f"""CREATE TABLE users (
        {ID},
        email text NOT NULL UNIQUE CHECK (email = lower(email)),
        password_hash text NOT NULL,
        role text NOT NULL
            CHECK (role IN ('caller', 'driver', 'hospital', 'dispatcher', 'admin')),
        hospital_id bigint REFERENCES hospitals,
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT hospital_staff_have_a_hospital
            CHECK ((role = 'hospital') = (hospital_id IS NOT NULL))
    )""",
    f"""CREATE TABLE refresh_tokens (
        {ID},
        user_id bigint NOT NULL REFERENCES users,
        family uuid NOT NULL,
        token_hash text NOT NULL UNIQUE,
        expires_at timestamptz NOT NULL,
        revoked_at timestamptz
    )""",
    "CREATE INDEX refresh_tokens_family ON refresh_tokens (family)",
    f"""CREATE TABLE ambulances (
        {ID},
        registration text NOT NULL UNIQUE,
        equipment text NOT NULL CHECK (equipment IN ('basic', 'advanced')),
        status text NOT NULL DEFAULT 'offline'
            CHECK (status IN ('offline', 'available', 'busy')),
        driver_id bigint UNIQUE REFERENCES users,
        last_seen_at timestamptz,
        {LOCATION.format(null="NULL")},
        CONSTRAINT working_units_have_a_driver_and_position
            CHECK (status = 'offline' OR (driver_id IS NOT NULL AND latitude IS NOT NULL
                   AND longitude IS NOT NULL AND last_seen_at IS NOT NULL))
    )""",
    """CREATE INDEX available_ambulances_location ON ambulances USING gist (location)
        WHERE status = 'available'""",
    f"""CREATE TABLE incidents (
        {ID},
        caller_id bigint NOT NULL REFERENCES users,
        idempotency_key text NOT NULL,
        request_digest text NOT NULL,
        severity smallint NOT NULL CHECK (severity BETWEEN 1 AND 4),
        {BED_TYPE},
        note text,
        status text NOT NULL DEFAULT 'requested'
            CHECK (status IN ('requested', 'offered', 'accepted', 'at_pickup',
                              'to_hospital', 'completed', 'cancelled')),
        created_at timestamptz NOT NULL DEFAULT now(),
        next_attempt_at timestamptz NOT NULL DEFAULT now(),
        {LOCATION.format(null="NOT NULL")},
        UNIQUE (caller_id, idempotency_key)
    )""",
    """CREATE INDEX waiting_incidents ON incidents (next_attempt_at)
        WHERE status = 'requested'""",
    f"""CREATE TABLE assignments (
        {ID},
        incident_id bigint NOT NULL REFERENCES incidents,
        ambulance_id bigint NOT NULL REFERENCES ambulances,
        status text NOT NULL DEFAULT 'offered'
            CHECK (status IN ('offered', 'accepted', 'rejected', 'expired', 'failed',
                              'cancelled', 'completed')),
        offer_expires_at timestamptz NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now()
    )""",
    # The final guard: a second active booking fails here even if the code is wrong.
    """CREATE UNIQUE INDEX one_active_trip_per_ambulance ON assignments (ambulance_id)
        WHERE status IN ('offered', 'accepted')""",
    """CREATE UNIQUE INDEX one_active_unit_per_incident ON assignments (incident_id)
        WHERE status IN ('offered', 'accepted')""",
    """CREATE INDEX open_offers ON assignments (offer_expires_at)
        WHERE status = 'offered'""",
    f"""CREATE TABLE bed_holds (
        {ID},
        incident_id bigint NOT NULL REFERENCES incidents,
        hospital_id bigint NOT NULL,
        {BED_TYPE},
        status text NOT NULL DEFAULT 'held' CHECK (status IN ('held', 'used', 'released')),
        expires_at timestamptz NOT NULL,
        FOREIGN KEY (hospital_id, bed_type) REFERENCES bed_inventory
    )""",
    """CREATE UNIQUE INDEX one_held_bed_per_incident ON bed_holds (incident_id)
        WHERE status = 'held'""",
    f"""CREATE TABLE dispatch_decisions (
        {ID},
        incident_id bigint NOT NULL REFERENCES incidents,
        ambulance_id bigint NOT NULL REFERENCES ambulances,
        strategy text NOT NULL,
        reasons jsonb NOT NULL,
        candidates jsonb NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now()
    )""",
    "CREATE INDEX dispatch_decisions_incident ON dispatch_decisions (incident_id)",
    f"""CREATE TABLE audit_log (
        {ID},
        at timestamptz NOT NULL DEFAULT now(),
        actor_id bigint REFERENCES users,
        action text NOT NULL,
        target text NOT NULL
    )""",
    """CREATE FUNCTION refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION '% is append-only', TG_TABLE_NAME; END $$""",
    *(
        f"""CREATE TRIGGER append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON {table}
            FOR EACH STATEMENT EXECUTE FUNCTION refuse_change()"""
        for table in ("audit_log", "dispatch_decisions")
    ),
]


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    op.execute(
        """DROP TABLE audit_log, dispatch_decisions, bed_holds, assignments, incidents,
           ambulances, refresh_tokens, users, bed_inventory, hospitals"""
    )
    op.execute("DROP FUNCTION refuse_change")
