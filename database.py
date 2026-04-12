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
            actual_winner_id INTEGER DEFAULT NULL,
            FOREIGN KEY (league_id) REFERENCES leagues(id),
            FOREIGN KEY (team1_id) REFERENCES teams(id),
            FOREIGN KEY (team2_id) REFERENCES teams(id),
            FOREIGN KEY (actual_winner_id) REFERENCES teams(id)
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
            FOREIGN KEY (team_id) REFERENCES teams(id)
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
    rows = conn.execute(
        f"""SELECT id FROM athlete_prs
            WHERE team_id IN ({placeholders}) AND event_name = ? AND gender = ?
            AND pr_seconds IS NOT NULL
            ORDER BY pr_seconds {order_dir}""",
        (*team_ids, event_name, gender)
    ).fetchall()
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
            ids = json.loads(row["athlete_ids_json"])
        else:
            ids = get_default_athlete_order(team_ids, event_name, gender, conn)

        for tid, pts in score_finals_event(ids, event_name, conn).items():
            totals[tid] = totals.get(tid, 0) + pts
    return totals