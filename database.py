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

        -- dual meets: one row per matchup, team1 vs team2
        -- actual_winner_id is NULL until the meet is marked complete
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

        -- one finals row per league
        CREATE TABLE IF NOT EXISTS finals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            league_id INTEGER NOT NULL UNIQUE,
            FOREIGN KEY (league_id) REFERENCES leagues(id)
        );

        -- scraped season bests: top 3 per event per team per gender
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

        -- drag-and-drop order for each event in a dual meet
        -- athlete_ids_json: JSON array of athlete_pr ids in placement order
        CREATE TABLE IF NOT EXISTS dual_meet_event_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            meet_id INTEGER NOT NULL,
            event_name TEXT NOT NULL,
            gender TEXT NOT NULL,
            athlete_ids_json TEXT NOT NULL DEFAULT '[]',
            FOREIGN KEY (meet_id) REFERENCES dual_meets(id),
            UNIQUE(meet_id, event_name, gender)
        );

        -- drag-and-drop order for each event in league finals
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
]

RELAY_EVENTS = {"4x100m Relay", "4x400m Relay"}

# Athletic.net event name mappings for scraping
ATHLETIC_NET_EVENT_MAP = {
    "4x100m Relay": "4x100 Meter Relay",
    "1600m": "1600 Meters",
    "110m Hurdles": "110 Meter Hurdles",
    "100m Hurdles": "100 Meter Hurdles",
    "400m": "400 Meters",
    "100m": "100 Meters",
    "800m": "800 Meters",
    "300m Hurdles": "300 Meter Hurdles",
    "200m": "200 Meters",
    "3200m": "3200 Meters",
    "4x400m Relay": "4x400 Meter Relay",
}

def get_events_for_gender(gender):
    return EVENTS_BOYS if gender == "M" else EVENTS_GIRLS

# ---------------------------
# SCORING HELPERS
# ---------------------------

DUAL_MEET_POINTS = {1: 5, 2: 3, 3: 1}
FINALS_POINTS    = {1: 8, 2: 6, 3: 4, 4: 2, 5: 1}
FINALS_STANDING_POINTS = {1: 5, 2: 4, 3: 3, 4: 2, 5: 1}

def score_dual_meet(ordered_athlete_ids, gender, conn):
    """
    Given an ordered list of athlete_pr IDs (1st to last),
    return {team_id: points} for this event.
    """
    scores = {}
    for place, athlete_id in enumerate(ordered_athlete_ids, start=1):
        pts = DUAL_MEET_POINTS.get(place, 0)
        if pts == 0:
            break
        row = conn.execute(
            "SELECT team_id FROM athlete_prs WHERE id = ?", (athlete_id,)
        ).fetchone()
        if row:
            tid = row["team_id"]
            scores[tid] = scores.get(tid, 0) + pts
    return scores

def score_finals_event(ordered_athlete_ids, conn):
    """
    Given an ordered list of athlete_pr IDs for a finals event,
    return {team_id: points}.
    """
    scores = {}
    for place, athlete_id in enumerate(ordered_athlete_ids, start=1):
        pts = FINALS_POINTS.get(place, 0)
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
    """
    Compute total event points for both teams in a dual meet.
    Returns {team_id: total_points}.
    """
    orders = conn.execute(
        "SELECT event_name, athlete_ids_json FROM dual_meet_event_orders WHERE meet_id = ? AND gender = ?",
        (meet_id, gender)
    ).fetchall()
    totals = {}
    for row in orders:
        ids = json.loads(row["athlete_ids_json"])
        event_scores = score_dual_meet(ids, gender, conn)
        for tid, pts in event_scores.items():
            totals[tid] = totals.get(tid, 0) + pts
    return totals

def compute_finals_total(finals_id, gender, conn):
    """
    Compute total event points for all teams in league finals.
    Returns {team_id: total_points}.
    """
    orders = conn.execute(
        "SELECT event_name, athlete_ids_json FROM finals_event_orders WHERE finals_id = ? AND gender = ?",
        (finals_id, gender)
    ).fetchall()
    totals = {}
    for row in orders:
        ids = json.loads(row["athlete_ids_json"])
        event_scores = score_finals_event(ids, conn)
        for tid, pts in event_scores.items():
            totals[tid] = totals.get(tid, 0) + pts
    return totals
