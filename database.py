import os
import sqlite3

DATABASE = os.environ.get("ECOTRACK_DB", "ecotrack.db")


USER_CHALLENGES_SQL = """
            CREATE TABLE IF NOT EXISTS user_challenges (
                user_id INTEGER NOT NULL
                    REFERENCES users(id) ON DELETE CASCADE,
                challenge_id INTEGER NOT NULL
                    REFERENCES challenges(id) ON DELETE CASCADE,
                completed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (user_id, challenge_id)
            )
"""


def get_connection():
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    # SQLite ignores foreign keys unless this is switched on per connection
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def _columns(connection, table):
    return [row["name"] for row in connection.execute(f"PRAGMA table_info({table})")]


def init_db():
    connection = get_connection()

    try:
        # ---- Migration from the old shared-data schema ----
        # Old tables are renamed (not deleted) so nothing is lost.
        activity_cols = _columns(connection, "activities")
        if activity_cols and "user_id" not in activity_cols:
            connection.execute(
                "ALTER TABLE activities RENAME TO activities_old_backup"
            )

        challenge_cols = _columns(connection, "challenges")
        if challenge_cols and "completed" in challenge_cols:
            connection.execute(
                "ALTER TABLE challenges RENAME TO challenges_old_backup"
            )

        # ---- Users ----
        connection.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                contact_number TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # ---- Activities (now owned by a user) ----
        connection.execute("""
            CREATE TABLE IF NOT EXISTS activities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL
                    REFERENCES users(id) ON DELETE CASCADE,
                activity_type TEXT NOT NULL,
                description TEXT NOT NULL,
                quantity REAL NOT NULL DEFAULT 1,
                co2_kg REAL NOT NULL DEFAULT 0,
                points INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_activities_user
            ON activities(user_id, created_at)
        """)

        # ---- Challenges (shared definitions only) ----
        connection.execute("""
            CREATE TABLE IF NOT EXISTS challenges (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                reward_points INTEGER NOT NULL DEFAULT 10,
                activity_type TEXT,
                target_count INTEGER NOT NULL DEFAULT 1
            )
        """)

        # Upgrade tables created by earlier versions
        cols = _columns(connection, "activities")
        if "quantity" not in cols:
            connection.execute(
                "ALTER TABLE activities ADD COLUMN quantity REAL NOT NULL DEFAULT 1")
            connection.execute(
                "ALTER TABLE activities ADD COLUMN co2_kg REAL NOT NULL DEFAULT 0")

        cols = _columns(connection, "challenges")
        if "target_count" not in cols:
            connection.execute("ALTER TABLE challenges ADD COLUMN activity_type TEXT")
            connection.execute(
                "ALTER TABLE challenges ADD COLUMN target_count INTEGER NOT NULL DEFAULT 1")
            # old sample challenges had no rules: remove them (and their completions)
            connection.execute("DELETE FROM challenges")

        # ---- Which user completed which challenge ----
        connection.execute(USER_CHALLENGES_SQL)

        # Repair: if user_challenges points at the wrong parent table (this can
        # happen after tables were renamed by an old upgrade), rebuild it.
        parents = {row["table"] for row in connection.execute(
            "PRAGMA foreign_key_list(user_challenges)")}
        if parents != {"users", "challenges"}:
            connection.execute("DROP TABLE user_challenges")
            connection.execute(USER_CHALLENGES_SQL)

        # Remove rows whose user or challenge no longer exists
        connection.execute(
            """
            DELETE FROM user_challenges
            WHERE user_id NOT IN (SELECT id FROM users)
               OR challenge_id NOT IN (SELECT id FROM challenges)
            """
        )

        # ---- Weekly reward results (one row per finished week) ----
        # user_id is NULL for a week where nobody earned points
        connection.execute("""
            CREATE TABLE IF NOT EXISTS weekly_winners (
                week_start TEXT PRIMARY KEY,
                user_id INTEGER
                    REFERENCES users(id) ON DELETE SET NULL,
                points INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Sample challenges, only if none exist
        existing = connection.execute(
            "SELECT COUNT(*) FROM challenges"
        ).fetchone()[0]

        if existing == 0:
            connection.executemany("""
                INSERT INTO challenges
                    (title, description, reward_points, activity_type, target_count)
                VALUES (?, ?, ?, ?, ?)
            """, [
                ("First Steps", "Log your very first eco activity.", 5, None, 1),
                ("Walker", "Log 5 walking activities.", 20, "Walking", 5),
                ("Pedal Power", "Log 5 cycling activities.", 25, "Cycling", 5),
                ("Green Thumb", "Plant 2 trees.", 40, "Tree Planting", 2),
                ("Recycling Hero", "Log 10 recycling activities.", 30, "Recycling", 10),
                ("Water Saver", "Log 5 water-saving activities.", 15, "Saving Water", 5),
                ("Eco Regular", "Log 20 activities of any kind.", 50, None, 20),
            ])

        connection.commit()

    finally:
        connection.close()


if __name__ == "__main__":
    init_db()
    print("EcoTrack database initialized successfully!")
