import sqlite3
import json
from pathlib import Path

DB_PATH = Path(__file__).parent / "league_simulator.db"

def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn

def init_db():
    conn = get_db()
    c = conn.cursor()
    c.executescript("""
        CREATE TABLE IF NOT EXISTS leagues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS teams (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            league_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            athletic_net_id TEXT NOT NULL,
            FOREIGN KEY (league_id) REFERENCES leagues(id)
        );

        CREATE TABLE IF NOT EXISTS dual_meets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            league_id INTEGER NOT NULL,
            team1_id INTEGER NOT NULL,
            team2_id INTEGER NOT NULL,
            actual_winner_male_id INTEGER DEFAULT NULL,
            actual_winner_female_id INTEGER DEFAULT NULL,
            FOREIGN KEY (league_id) REFERENCES leagues(id),
            FOREIGN KEY (team1_id) REFERENCES teams(id),
            FOREIGN KEY (team2_id) REFERENCES teams(id)
        );

        CREATE TABLE IF NOT EXISTS finals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            league_id INTEGER NOT NULL UNIQUE,
            FOREIGN KEY (league_id) REFERENCES leagues(id)
        );

        CREATE TABLE IF NOT EXISTS athlete_prs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            team_id INTEGER NOT NULL,
            event_name TEXT NOT NULL,
            gender TEXT NOT NULL CHECK(gender IN ('M', 'F')),
            athlete_name TEXT NOT NULL,
            grade TEXT,
            pr_time TEXT,
            pr_seconds REAL,
            athletic_net_id INTEGER,
            FOREIGN KEY (team_id) REFERENCES teams(id)
        );

        CREATE TABLE IF NOT EXISTS athlete_metadata (
            athletic_net_id INTEGER PRIMARY KEY,
            notes TEXT NOT NULL DEFAULT '',
            is_injured INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS dual_meet_event_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            meet_id INTEGER NOT NULL,
            event_name TEXT NOT NULL,
            gender TEXT NOT NULL,
            athlete_ids_json TEXT NOT NULL DEFAULT '[]',
            FOREIGN KEY (meet_id) REFERENCES dual_meets(id),
            UNIQUE(meet_id, event_name, gender)
        );

        CREATE TABLE IF NOT EXISTS finals_event_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            finals_id INTEGER NOT NULL,
            event_name TEXT NOT NULL,
            gender TEXT NOT NULL,
            athlete_ids_json TEXT NOT NULL DEFAULT '[]',
            FOREIGN KEY (finals_id) REFERENCES finals(id),
            UNIQUE(finals_id, event_name, gender)
        );
    """)
    conn.commit()
    conn.close()

def migrate_event_names():
    """Rename any stale long-form event names to canonical short names."""
    name_map = {
        "100 Meters": "100m",
        "200 Meters": "200m",
        "400 Meters": "400m",
        "800 Meters": "800m",
        "1600 Meters": "1600m",
        "1 Mile": "1600m",
        "3200 Meters": "3200m",
        "2 Mile": "3200m",
        "110 Meter Hurdles": "110m Hurdles",
        "110 Meters Hurdles": "110m Hurdles",
        "100 Meter Hurdles": "100m Hurdles",
        "100 Meters Hurdles": "100m Hurdles",
        "300 Meter Hurdles": "300m Hurdles",
        "300 Meters Hurdles": "300m Hurdles",
        "4x100 Relay": "4x100m Relay",
        "4 x 100 Meter Relay": "4x100m Relay",
        "4x100 Meter Relay": "4x100m Relay",
        "4x400 Relay": "4x400m Relay",
        "4 x 400 Meter Relay": "4x400m Relay",
        "4x400 Meter Relay": "4x400m Relay",
    }
    conn = get_db()
    for old, new in name_map.items():
        for table in ("athlete_prs", "dual_meet_event_orders", "finals_event_orders"):
            conn.execute(f"UPDATE {table} SET event_name = ? WHERE event_name = ?", (new, old))
    conn.commit()
    conn.close()

def migrate_db():
    """Add missing columns to existing DB tables."""
    conn = get_db()
    dual_cols = [r["name"] for r in conn.execute("PRAGMA table_info(dual_meets)").fetchall()]
    if "actual_winner_male_id" not in dual_cols:
        conn.execute("ALTER TABLE dual_meets ADD COLUMN actual_winner_male_id INTEGER DEFAULT NULL")
    if "actual_winner_female_id" not in dual_cols:
        conn.execute("ALTER TABLE dual_meets ADD COLUMN actual_winner_female_id INTEGER DEFAULT NULL")
    team_cols = [r["name"] for r in conn.execute("PRAGMA table_info(teams)").fetchall()]
    if "logo_url" not in team_cols:
        conn.execute("ALTER TABLE teams ADD COLUMN logo_url TEXT")
    pr_cols = [r["name"] for r in conn.execute("PRAGMA table_info(athlete_prs)").fetchall()]
    if "athletic_net_id" not in pr_cols:
        conn.execute("ALTER TABLE athlete_prs ADD COLUMN athletic_net_id INTEGER")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS athlete_metadata (
            athletic_net_id INTEGER PRIMARY KEY,
            notes TEXT NOT NULL DEFAULT '',
            is_injured INTEGER NOT NULL DEFAULT 0
        )
    """)
    conn.commit()
    conn.close()

# ---------------------------
# EVENTS CONFIG
# ---------------------------

EVENTS_BOYS = [
    "4x100m Relay",
    "1600m",
    "110m Hurdles",
    "400m",
    "100m",
    "800m",
    "300m Hurdles",
    "200m",
    "3200m",
    "4x400m Relay",
    "Shot Put",
    "Discus",
    "High Jump",
    "Long Jump",
    "Triple Jump",
]

EVENTS_GIRLS = [
    "4x100m Relay",
    "1600m",
    "100m Hurdles",
    "400m",
    "100m",
    "800m",
    "300m Hurdles",
    "200m",
    "3200m",
    "4x400m Relay",
    "Shot Put",
    "Discus",
    "High Jump",
    "Long Jump",
    "Triple Jump",
]

RELAY_EVENTS = {"4x100m Relay", "4x400m Relay"}

# Field events — marks are distances (higher = better), not times
FIELD_EVENTS = {"Shot Put", "Discus", "High Jump", "Long Jump", "Triple Jump"}

def is_field_event(event_name):
    return event_name in FIELD_EVENTS

def get_events_for_gender(gender):
    return EVENTS_BOYS if gender == "M" else EVENTS_GIRLS

# Maps our display names → prefix strings to match against the event-records page headers
# We use startswith matching so "110m Hurdles - 39"..." matches "110m Hurdles"
ANET_EVENT_PREFIXES = {
    "4x100m Relay":  ["4x100 Relay", "4 x 100"],
    "1600m":         ["1600 Meters"],
    "110m Hurdles":  ["110m Hurdles"],
    "100m Hurdles":  ["100m Hurdles"],
    "400m":          ["400 Meters"],
    "100m":          ["100 Meters"],
    "800m":          ["800 Meters"],
    "300m Hurdles":  ["300m Hurdles"],
    "200m":          ["200 Meters"],
    "3200m":         ["3200 Meters"],
    "4x400m Relay":  ["4x400 Relay", "4 x 400"],
    "Shot Put":      ["Shot Put"],
    "Discus":        ["Discus"],
    "High Jump":     ["High Jump"],
    "Long Jump":     ["Long Jump"],
    "Triple Jump":   ["Triple Jump"],
}

def event_header_matches(header_text, display_name):
    """
    Return True if the event-records page header matches our display name.
    Uses prefix matching so hurdle height suffixes are ignored.
    """
    h = header_text.strip().lower()
    for prefix in ANET_EVENT_PREFIXES.get(display_name, []):
        if h.startswith(prefix.lower()):
            return True
    return False

# ---------------------------
# SCORING HELPERS
# ---------------------------

DUAL_MEET_POINTS     = {1: 5, 2: 3, 3: 1}
FINALS_POINTS        = {1: 8, 2: 6, 3: 4, 4: 2, 5: 1}
FINALS_STANDING_POINTS = {1: 5, 2: 4, 3: 3, 4: 2, 5: 1}

def get_default_athlete_order(team_ids, event_name, gender, conn):
    """Return athlete IDs sorted best-first (fastest for track, highest for field)."""
    placeholders = ",".join("?" * len(team_ids))
    order_dir = "DESC" if is_field_event(event_name) else "ASC"

    if event_name in RELAY_EVENTS:
        # For relays, include rows with NULL marks so all teams appear in the simulator.
        # Sort NULLs to the end of the list.
        query = f"SELECT id FROM athlete_prs WHERE team_id IN ({placeholders}) AND event_name = ? AND gender = ? ORDER BY CASE WHEN pr_seconds IS NULL THEN 1 ELSE 0 END, pr_seconds {order_dir}"
    else:
        # For individual events, only show athletes who have a recorded mark.
        query = f"SELECT id FROM athlete_prs WHERE team_id IN ({placeholders}) AND event_name = ? AND gender = ? AND pr_seconds IS NOT NULL ORDER BY pr_seconds {order_dir}"

    rows = conn.execute(query, (*team_ids, event_name, gender)).fetchall()
    return [r["id"] for r in rows]

def score_dual_meet(ordered_athlete_ids, event_name, conn):
    scores = {}
    # Relays in dual meets score 5 for 1st and 0 for everyone else.
    pts_map = {1: 5} if event_name in RELAY_EVENTS else DUAL_MEET_POINTS
    for place, athlete_id in enumerate(ordered_athlete_ids, start=1):
        pts = pts_map.get(place, 0)
        if pts == 0:
            break
        row = conn.execute(
            "SELECT team_id FROM athlete_prs WHERE id = ?", (athlete_id,)
        ).fetchone()
        if row:
            tid = row["team_id"]
            scores[tid] = scores.get(tid, 0) + pts
    return scores

def score_finals_event(ordered_athlete_ids, event_name, conn):
    scores = {}
    # Relays in finals score normal points except 5th place gets 0.
    pts_map = {1: 8, 2: 6, 3: 4, 4: 2} if event_name in RELAY_EVENTS else FINALS_POINTS
    for place, athlete_id in enumerate(ordered_athlete_ids, start=1):
        pts = pts_map.get(place, 0)
        if pts == 0:
            break
        row = conn.execute(
            "SELECT team_id FROM athlete_prs WHERE id = ?", (athlete_id,)
        ).fetchone()
        if row:
            tid = row["team_id"]
            scores[tid] = scores.get(tid, 0) + pts
    return scores

def compute_dual_meet_total(meet_id, gender, conn):
    meet = conn.execute("SELECT team1_id, team2_id FROM dual_meets WHERE id = ?", (meet_id,)).fetchone()
    if not meet:
        return {}
    team_ids = [meet["team1_id"], meet["team2_id"]]
    events = get_events_for_gender(gender)
    totals = {}

    for event_name in events:
        row = conn.execute(
            "SELECT athlete_ids_json FROM dual_meet_event_orders WHERE meet_id = ? AND event_name = ? AND gender = ?",
            (meet_id, event_name, gender)
        ).fetchone()

        if row:
            ids = json.loads(row["athlete_ids_json"])
        else:
            ids = get_default_athlete_order(team_ids, event_name, gender, conn)

        for tid, pts in score_dual_meet(ids, event_name, conn).items():
            totals[tid] = totals.get(tid, 0) + pts
    return totals

def resolve_finals_athlete_ids(stored_json, event_name, gender, conn):
    """
    Convert stored finals athlete list to current integer IDs.

    Stored format is either:
      - new: [{"n": athlete_name, "t": team_id}, ...]
      - legacy: [int, int, ...]   (kept for backward-compat)

    Returns a list of valid current IDs in the same order, dropping any
    athletes whose name+team no longer exists in athlete_prs.
    """
    items = json.loads(stored_json)
    if not items:
        return []
    if isinstance(items[0], int):
        # Legacy integer list — return as-is (will break on re-sync, but safe)
        return items
    result = []
    for entry in items:
        name = entry.get("n")
        team_id = entry.get("t")
        row = conn.execute(
            "SELECT id FROM athlete_prs WHERE athlete_name = ? AND team_id = ? AND event_name = ? AND gender = ?",
            (name, team_id, event_name, gender)
        ).fetchone()
        if row:
            result.append(row["id"])
    return result


# ---------------------------
# XC MEET SIMULATOR
# ---------------------------

def init_xc_db():
    conn = get_db()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS xc_conferences (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS xc_leagues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conference_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            FOREIGN KEY (conference_id) REFERENCES xc_conferences(id)
        );
        CREATE TABLE IF NOT EXISTS xc_teams (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            league_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            athletic_net_id TEXT NOT NULL,
            logo_url TEXT,
            FOREIGN KEY (league_id) REFERENCES xc_leagues(id)
        );
        CREATE TABLE IF NOT EXISTS xc_athletes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            team_id INTEGER NOT NULL,
            gender TEXT NOT NULL CHECK(gender IN ('M','F')),
            name TEXT NOT NULL,
            grade TEXT,
            three_mile_seconds REAL,
            athletic_net_id INTEGER,
            FOREIGN KEY (team_id) REFERENCES xc_teams(id)
        );
        CREATE TABLE IF NOT EXISTS xc_score_overrides (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conference_id INTEGER NOT NULL,
            gender TEXT NOT NULL CHECK(gender IN ('M','F')),
            scores_json TEXT NOT NULL DEFAULT '{}',
            UNIQUE(conference_id, gender),
            FOREIGN KEY (conference_id) REFERENCES xc_conferences(id)
        );
        CREATE TABLE IF NOT EXISTS xc_placements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conference_id INTEGER NOT NULL,
            meet_type TEXT NOT NULL CHECK(meet_type IN ('preview','finals','noseniors')),
            gender TEXT NOT NULL CHECK(gender IN ('M','F')),
            athlete_ids_json TEXT NOT NULL DEFAULT '[]',
            UNIQUE(conference_id, meet_type, gender),
            FOREIGN KEY (conference_id) REFERENCES xc_conferences(id)
        );
    """)
    conn.commit()
    conn.close()


def migrate_xc_athletes():
    """Add athletic_net_id column to xc_athletes if missing."""
    conn = get_db()
    try:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(xc_athletes)").fetchall()]
        if "athletic_net_id" not in cols:
            conn.execute("ALTER TABLE xc_athletes ADD COLUMN athletic_net_id INTEGER")
            conn.commit()
    finally:
        conn.close()


def migrate_xc_placements():
    """Rename finals1→finals, drop finals2 rows, update CHECK constraint."""
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='xc_placements'"
        ).fetchone()
        if not row or "finals1" not in row["sql"]:
            return  # Table doesn't exist yet or already migrated
        conn.executescript("""
            DROP TABLE IF EXISTS xc_placements_new;
            UPDATE xc_placements SET meet_type = 'finals' WHERE meet_type = 'finals1';
            DELETE FROM xc_placements WHERE meet_type = 'finals2';
            CREATE TABLE xc_placements_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conference_id INTEGER NOT NULL,
                meet_type TEXT NOT NULL CHECK(meet_type IN ('preview','finals','noseniors')),
                gender TEXT NOT NULL CHECK(gender IN ('M','F')),
                athlete_ids_json TEXT NOT NULL DEFAULT '[]',
                UNIQUE(conference_id, meet_type, gender),
                FOREIGN KEY (conference_id) REFERENCES xc_conferences(id)
            );
            INSERT INTO xc_placements_new
                SELECT id, conference_id, meet_type, gender, athlete_ids_json
                FROM xc_placements;
            DROP TABLE xc_placements;
            ALTER TABLE xc_placements_new RENAME TO xc_placements;
        """)
    except Exception:
        pass
    finally:
        conn.close()


def get_xc_default_placement(conference_id, gender, conn):
    """Return xc_athlete IDs for this conference+gender, sorted fastest first."""
    rows = conn.execute("""
        SELECT xa.id
        FROM xc_athletes xa
        JOIN xc_teams xt ON xa.team_id = xt.id
        JOIN xc_leagues xl ON xt.league_id = xl.id
        WHERE xl.conference_id = ? AND xa.gender = ?
        ORDER BY CASE WHEN xa.three_mile_seconds IS NULL THEN 1 ELSE 0 END,
                 xa.three_mile_seconds ASC
    """, (conference_id, gender)).fetchall()
    return [r["id"] for r in rows]


def compute_finals_total(finals_id, gender, conn):
    f_row = conn.execute("SELECT league_id FROM finals WHERE id = ?", (finals_id,)).fetchone()
    if not f_row:
        return {}
    teams = conn.execute("SELECT id FROM teams WHERE league_id = ?", (f_row["league_id"],)).fetchall()
    team_ids = [t["id"] for t in teams]
    events = get_events_for_gender(gender)
    totals = {}

    for event_name in events:
        row = conn.execute(
            "SELECT athlete_ids_json FROM finals_event_orders WHERE finals_id = ? AND event_name = ? AND gender = ?",
            (finals_id, event_name, gender)
        ).fetchone()

        if row:
            ids = resolve_finals_athlete_ids(row["athlete_ids_json"], event_name, gender, conn)
        else:
            ids = get_default_athlete_order(team_ids, event_name, gender, conn)

        for tid, pts in score_finals_event(ids, event_name, conn).items():
            totals[tid] = totals.get(tid, 0) + pts
    return totals