import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path


@contextmanager
def connect(path: Path) -> Iterator[sqlite3.Connection]:
    # Finish the transaction and close the connection before returning a response.
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        yield db


def initialize(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as db:
        db.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS rooms (
                position INTEGER PRIMARY KEY,
                id TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                kind TEXT NOT NULL,
                area REAL
            );
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                username_key TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('admin', 'member')),
                enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1))
            );
            CREATE TABLE IF NOT EXISTS room_permissions (
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
                access TEXT NOT NULL CHECK (access IN ('view', 'control')),
                PRIMARY KEY (user_id, room_id)
            );
            CREATE INDEX IF NOT EXISTS room_grants ON room_permissions(room_id);
            CREATE TRIGGER IF NOT EXISTS clear_grants_on_role_change
                AFTER UPDATE OF role ON users WHEN OLD.role != NEW.role
            BEGIN
                DELETE FROM room_permissions WHERE user_id = NEW.id;
            END;
            CREATE TABLE IF NOT EXISTS user_cinema_access (
                user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE
            );
            CREATE TRIGGER IF NOT EXISTS clear_cinema_on_role_change
                AFTER UPDATE OF role ON users WHEN OLD.role != NEW.role
            BEGIN
                DELETE FROM user_cinema_access WHERE user_id = NEW.id;
            END;
            CREATE TABLE IF NOT EXISTS sessions (
                digest BLOB PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS user_sessions ON sessions(user_id);
            CREATE TABLE IF NOT EXISTS login_failures (
                username_key TEXT NOT NULL,
                failed_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS ha_connection (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                revision INTEGER NOT NULL DEFAULT 0,
                config_version INTEGER NOT NULL DEFAULT 0 CHECK (config_version >= 0),
                url TEXT,
                encrypted_token BLOB,
                status TEXT NOT NULL DEFAULT 'unconfigured',
                last_attempt TEXT,
                last_sync TEXT,
                error TEXT,
                snapshot TEXT
            );
            INSERT OR IGNORE INTO ha_connection (id) VALUES (1);
            CREATE TABLE IF NOT EXISTS room_bindings (
                id TEXT PRIMARY KEY,
                kind TEXT NOT NULL CHECK (kind IN ('device', 'entity')),
                target_id TEXT NOT NULL,
                name TEXT NOT NULL,
                room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
                UNIQUE(kind, target_id)
            );
            CREATE INDEX IF NOT EXISTS room_devices ON room_bindings(room_id);
            CREATE TABLE IF NOT EXISTS room_temperature_sources (
                room_id TEXT PRIMARY KEY REFERENCES rooms(id) ON DELETE CASCADE,
                id TEXT NOT NULL,
                binding_id TEXT NOT NULL UNIQUE REFERENCES room_bindings(id) ON DELETE CASCADE,
                entity_id TEXT NOT NULL
            );
            -- Rebinding replaces the opaque ID, even for a move back to the same room.
            CREATE TRIGGER IF NOT EXISTS clear_room_temperature_on_move
                AFTER UPDATE OF id, room_id ON room_bindings
                WHEN OLD.id != NEW.id OR OLD.room_id != NEW.room_id
            BEGIN
                DELETE FROM room_temperature_sources WHERE binding_id = OLD.id;
            END;
            CREATE TABLE IF NOT EXISTS floor_plan (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                revision INTEGER NOT NULL DEFAULT 0
            );
            INSERT OR IGNORE INTO floor_plan (id) VALUES (1);
            -- Row existence is the write-version barrier, even for a new,
            -- previously empty home. The immutable copy contains layout only.
            CREATE TABLE IF NOT EXISTS floor_conversion (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                original TEXT
            );
            CREATE TABLE IF NOT EXISTS floor_levels (
                id TEXT PRIMARY KEY NOT NULL,
                name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                elevation INTEGER NOT NULL UNIQUE CHECK (elevation BETWEEN -30000 AND 30000),
                CHECK ((id = 'ground') = (elevation = 0))
            );
            INSERT INTO floor_levels (id, name, elevation) VALUES ('ground', '1F', 0)
                ON CONFLICT(id) DO NOTHING;
            CREATE TABLE IF NOT EXISTS floor_rooms (
                room_id TEXT PRIMARY KEY REFERENCES rooms(id) ON DELETE CASCADE,
                position INTEGER NOT NULL,
                layout TEXT NOT NULL,
                level_id TEXT NOT NULL REFERENCES floor_levels(id) ON DELETE RESTRICT
            );
            -- Derived together with floor_rooms. Only the owner stores the
            -- aperture itself. Position -1 denotes an open boundary.
            CREATE TABLE IF NOT EXISTS floor_neighbors (
                owner_id TEXT NOT NULL REFERENCES floor_rooms(room_id) ON DELETE RESTRICT,
                position INTEGER NOT NULL CHECK (position >= -1),
                neighbor_id TEXT NOT NULL REFERENCES floor_rooms(room_id) ON DELETE RESTRICT,
                CHECK (owner_id != neighbor_id),
                PRIMARY KEY (owner_id, position, neighbor_id)
            );
            -- Each placement belongs to exactly one level. Derive level IDs
            -- from the endpoints rather than persisting conflicting copies.
            CREATE TABLE IF NOT EXISTS floor_structures (
                id TEXT PRIMARY KEY NOT NULL,
                position INTEGER NOT NULL,
                lower_room_id TEXT NOT NULL REFERENCES floor_rooms(room_id) ON DELETE RESTRICT,
                upper_room_id TEXT NOT NULL REFERENCES floor_rooms(room_id) ON DELETE RESTRICT,
                kind TEXT NOT NULL CHECK (kind IN ('stairs', 'opening', 'void')),
                x INTEGER NOT NULL,
                y INTEGER NOT NULL,
                width INTEGER NOT NULL,
                depth INTEGER NOT NULL,
                direction TEXT CHECK (direction IN ('north', 'east', 'south', 'west')),
                CHECK (lower_room_id != upper_room_id),
                CHECK ((kind = 'stairs') = (direction IS NOT NULL))
            );
            CREATE TABLE IF NOT EXISTS surface_textures (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                name_key TEXT NOT NULL UNIQUE,
                width INTEGER NOT NULL,
                height INTEGER NOT NULL,
                digest BLOB NOT NULL UNIQUE,
                data BLOB NOT NULL,
                thumbnail BLOB NOT NULL
            );
            -- The layout holds the finishes. Keep their references in the
            -- same transaction for referential integrity and library counts.
            CREATE TABLE IF NOT EXISTS floor_texture_refs (
                room_id TEXT NOT NULL REFERENCES floor_rooms(room_id) ON DELETE CASCADE,
                texture_id TEXT NOT NULL REFERENCES surface_textures(id) ON DELETE RESTRICT,
                uses INTEGER NOT NULL CHECK (uses > 0),
                PRIMARY KEY (room_id, texture_id)
            );
            CREATE INDEX IF NOT EXISTS texture_uses ON floor_texture_refs(texture_id);
            CREATE TABLE IF NOT EXISTS furniture_models (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                name_key TEXT NOT NULL UNIQUE,
                category TEXT NOT NULL,
                width INTEGER NOT NULL,
                depth INTEGER NOT NULL,
                height INTEGER NOT NULL,
                format TEXT NOT NULL CHECK (format IN ('glb', 'gltf')),
                digest BLOB NOT NULL UNIQUE,
                data BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS floor_items (
                room_id TEXT NOT NULL REFERENCES floor_rooms(room_id) ON DELETE CASCADE,
                position INTEGER NOT NULL,
                kind TEXT NOT NULL,
                x INTEGER NOT NULL,
                y INTEGER NOT NULL,
                rotation INTEGER NOT NULL,
                binding_id TEXT UNIQUE REFERENCES room_bindings(id) ON UPDATE SET NULL ON DELETE SET NULL,
                width INTEGER,
                depth INTEGER,
                height INTEGER,
                material TEXT,
                color TEXT,
                model_id TEXT REFERENCES furniture_models(id) ON DELETE RESTRICT,
                PRIMARY KEY (room_id, position)
            );
            CREATE TABLE IF NOT EXISTS floor_points (
                binding_id TEXT PRIMARY KEY NOT NULL REFERENCES room_bindings(id) ON DELETE CASCADE,
                room_id TEXT NOT NULL REFERENCES floor_rooms(room_id) ON DELETE CASCADE,
                location TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS points_in_room ON floor_points(room_id);
            CREATE TRIGGER IF NOT EXISTS remove_point_on_move
                BEFORE UPDATE OF id,room_id ON room_bindings
                WHEN (NEW.id != OLD.id OR NEW.room_id != OLD.room_id)
                    AND EXISTS (SELECT 1 FROM floor_points WHERE binding_id = OLD.id)
            BEGIN
                DELETE FROM floor_points WHERE binding_id = OLD.id;
                UPDATE floor_plan SET revision = revision + 1;
            END;
            CREATE TRIGGER IF NOT EXISTS invalidate_unbound_point
                BEFORE DELETE ON room_bindings
                WHEN EXISTS (SELECT 1 FROM floor_points WHERE binding_id = OLD.id)
            BEGIN
                UPDATE floor_plan SET revision = revision + 1;
            END;
            -- Invalidate open editors even when a change came from the room or HA API.
            CREATE TRIGGER IF NOT EXISTS floor_room_removed
                BEFORE DELETE ON rooms WHEN EXISTS (SELECT 1 FROM floor_rooms WHERE room_id = OLD.id)
            BEGIN
                UPDATE floor_plan SET revision = revision + 1;
            END;
            CREATE TRIGGER IF NOT EXISTS floor_lamp_unbound
                AFTER UPDATE OF binding_id ON floor_items
                WHEN OLD.binding_id IS NOT NULL AND NEW.binding_id IS NULL
                    AND EXISTS (SELECT 1 FROM rooms WHERE id = OLD.room_id)
            BEGIN
                UPDATE floor_plan SET revision = revision + 1;
            END;
        """)
        if not any(row["name"] == "level_id" for row in db.execute("PRAGMA table_info(floor_rooms)")):
            # SQLite requires a NULL default when adding a foreign key to a
            # populated table. Preserve the rows and all cascading dependants
            # in place, then enforce NOT NULL for future writes on legacy DBs.
            db.execute("ALTER TABLE floor_rooms ADD COLUMN level_id TEXT REFERENCES floor_levels(id) ON DELETE RESTRICT")
            db.execute("UPDATE floor_rooms SET level_id = 'ground'")
            for operation in ("INSERT", "UPDATE"):
                db.execute(f"""
                    CREATE TRIGGER floor_room_level_{operation}
                    BEFORE {operation} ON floor_rooms WHEN NEW.level_id IS NULL
                    BEGIN
                        SELECT RAISE(ABORT, 'floor_rooms.level_id is required');
                    END
                """)
        # NULL keeps the model defaults. Add only missing overrides and preserve
        # existing dimensions, bindings, order and revision under the write lock.
        columns = {row["name"] for row in db.execute("PRAGMA table_info(floor_items)")}
        overrides = {
            "width": "INTEGER", "depth": "INTEGER", "height": "INTEGER", "material": "TEXT", "color": "TEXT",
            "model_id": "TEXT REFERENCES furniture_models(id) ON DELETE RESTRICT",
        }
        for name, affinity in overrides.items():
            if name not in columns:
                db.execute(f"ALTER TABLE floor_items ADD COLUMN {name} {affinity}")
        db.execute("CREATE INDEX IF NOT EXISTS model_placements ON floor_items(model_id) WHERE model_id IS NOT NULL")
