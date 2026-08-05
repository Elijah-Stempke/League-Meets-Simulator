import json
import subprocess
import time
import random
import threading
from flask import Flask, jsonify, request, render_template, Response
from meet_scraper import run_meet_scrape, ALL_EVENTS
from college_scraper import run_college_scrape, COLLEGE_EVENTS
from xc_scraper import run_xc_scrape, scrape_xc_team_for_sim
import config as cfg
from database import (
    init_db, migrate_event_names, migrate_db, init_xc_db, migrate_xc_placements, migrate_xc_athletes, get_db,
    get_xc_default_placement,
    get_default_athlete_order,
    get_events_for_gender,
    compute_dual_meet_total, compute_finals_total,
    resolve_finals_athlete_ids, 
    RELAY_EVENTS,
    DUAL_MEET_POINTS, FINALS_POINTS, FINALS_STANDING_POINTS
)
from scraper import scrape_team, scrape_event_for_teams, parse_time_to_seconds, parse_distance_to_inches, save_creds, get_creds_status
from database import is_field_event
from itertools import combinations

app = Flask(__name__)
init_db()
migrate_event_names()
migrate_db()
init_xc_db()
migrate_xc_athletes()
migrate_xc_placements()

# Track active scrape jobs so we can report status
scrape_status = {}  # key -> {"running": bool, "message": str}

# Meet scraper jobs
meet_scrape_jobs = {}  # key -> {"running", "message", "progress", "csv_data", "error"}
college_scrape_jobs = {}  # key -> {"running", "message", "progress", "csv_data", "error"}
xc_scrape_jobs = {}   # key -> {"running", "message", "progress", "csv_data", "error"}
xcsim_sync_jobs = {}  # key -> {"running", "message", "count", "error"}

# ---------------------------
# PAGES
# ---------------------------

@app.route("/")
def index():
    return render_template("index.html", app_config={
        "default_page": cfg.default_page,
    })

# ---------------------------
# LEAGUE ROUTES
# ---------------------------

@app.route("/api/leagues", methods=["GET"])
def get_leagues():
    conn = get_db()
    leagues = conn.execute("SELECT * FROM leagues ORDER BY created_at DESC").fetchall()
    conn.close()
    return jsonify([dict(l) for l in leagues])


@app.route("/api/leagues", methods=["POST"])
def create_league():
    data = request.json
    name = data.get("name", "").strip()
    teams = data.get("teams", [])  # [{athletic_net_id}, ...]

    if not name or len(teams) != 5:
        return jsonify({"error": "League name and exactly 5 teams required"}), 400

    conn = get_db()
    try:
        cur = conn.execute("INSERT INTO leagues (name) VALUES (?)", (name,))
        league_id = cur.lastrowid

        team_ids = []
        anet_ids = []
        for t in teams:
            anet_id = t["athletic_net_id"]
            cur2 = conn.execute(
                "INSERT INTO teams (league_id, name, athletic_net_id) VALUES (?, ?, ?)",
                (league_id, f"Team {anet_id}", anet_id)
            )
            team_ids.append(cur2.lastrowid)
            anet_ids.append(anet_id)

        for t1, t2 in combinations(team_ids, 2):
            conn.execute(
                "INSERT INTO dual_meets (league_id, team1_id, team2_id) VALUES (?, ?, ?)",
                (league_id, t1, t2)
            )
        conn.execute("INSERT INTO finals (league_id) VALUES (?)", (league_id,))
        conn.commit()

        # Auto-trigger scrape for all teams
        def run_all_scrapes(t_ids, a_ids):
            for tid, anet_id in zip(t_ids, a_ids):
                job_key = f"team_{tid}_B"
                scrape_status[job_key] = {"running": True, "message": f"Scraping {anet_id}..."}
                try:
                    scrape_team(tid, anet_id, "B",
                        status_callback=lambda msg, k=job_key: scrape_status.update({k: {"running": True, "message": msg}}))
                    scrape_status[job_key] = {"running": False, "message": "Done"}
                except Exception as e:
                    scrape_status[job_key] = {"running": False, "message": f"Error: {e}"}
                time.sleep(random.uniform(2.0, 3.0))

        threading.Thread(target=run_all_scrapes, args=(team_ids, anet_ids), daemon=True).start()

        return jsonify({"id": league_id, "name": name}), 201
    finally:
        conn.close()


@app.route("/api/leagues/<int:league_id>", methods=["DELETE"])
def delete_league(league_id):
    conn = get_db()
    try:
        # Get team ids for cleanup
        teams = conn.execute("SELECT id FROM teams WHERE league_id = ?", (league_id,)).fetchall()
        team_ids = [t["id"] for t in teams]

        if team_ids:
            placeholders = ",".join("?" * len(team_ids))
            conn.execute(f"DELETE FROM athlete_prs WHERE team_id IN ({placeholders})", team_ids)

        meets = conn.execute("SELECT id FROM dual_meets WHERE league_id = ?", (league_id,)).fetchall()
        for m in meets:
            conn.execute("DELETE FROM dual_meet_event_orders WHERE meet_id = ?", (m["id"],))
        conn.execute("DELETE FROM dual_meets WHERE league_id = ?", (league_id,))

        finals = conn.execute("SELECT id FROM finals WHERE league_id = ?", (league_id,)).fetchone()
        if finals:
            conn.execute("DELETE FROM finals_event_orders WHERE finals_id = ?", (finals["id"],))
        conn.execute("DELETE FROM finals WHERE league_id = ?", (league_id,))

        conn.execute("DELETE FROM teams WHERE league_id = ?", (league_id,))
        conn.execute("DELETE FROM leagues WHERE id = ?", (league_id,))
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


# ---------------------------
# TEAM ROUTES
# ---------------------------

@app.route("/api/leagues/<int:league_id>/teams", methods=["GET"])
def get_teams(league_id):
    conn = get_db()
    teams = conn.execute(
        "SELECT * FROM teams WHERE league_id = ? ORDER BY id", (league_id,)
    ).fetchall()
    conn.close()
    return jsonify([dict(t) for t in teams])



# ---------------------------
# DUAL MEET ROUTES
# ---------------------------

@app.route("/api/leagues/<int:league_id>/dual-meets", methods=["GET"])
def get_dual_meets(league_id):
    conn = get_db()
    meets = conn.execute(
        """SELECT dm.*, 
                  t1.name as team1_name, t1.athletic_net_id as team1_anet_id, t2.name as team2_name, t2.athletic_net_id as team2_anet_id,
                  awm.name as actual_winner_male_name,
                  awf.name as actual_winner_female_name
           FROM dual_meets dm
           JOIN teams t1 ON dm.team1_id = t1.id
           JOIN teams t2 ON dm.team2_id = t2.id
           LEFT JOIN teams awm ON dm.actual_winner_male_id = awm.id
           LEFT JOIN teams awf ON dm.actual_winner_female_id = awf.id
           WHERE dm.league_id = ?
           ORDER BY dm.id""",
        (league_id,)
    ).fetchall()
    conn.close()
    return jsonify([dict(m) for m in meets])


@app.route("/api/dual-meets/<int:meet_id>/winner", methods=["POST"])
def set_dual_meet_winner(meet_id):
    data = request.json
    winner_id = data.get("winner_id")  # Can be None to clear
    gender = data.get("gender") # "M" or "F"

    if gender == "M":
        update_col = "actual_winner_male_id"
    elif gender == "F":
        update_col = "actual_winner_female_id"
    else:
        return jsonify({"error": "Invalid gender specified"}), 400

    conn = get_db()
    conn.execute(
        f"UPDATE dual_meets SET {update_col} = ? WHERE id = ?", (winner_id, meet_id)
    )
    conn.commit()
    conn.close()
    return jsonify({"ok": True})


@app.route("/api/dual-meets/<int:meet_id>/event-order", methods=["GET"])
def get_dual_meet_event_order(meet_id):
    gender = request.args.get("gender", "M")
    event_name = request.args.get("event")

    conn = get_db()
    row = conn.execute(
        """SELECT athlete_ids_json FROM dual_meet_event_orders
           WHERE meet_id = ? AND event_name = ? AND gender = ?""",
        (meet_id, event_name, gender)
    ).fetchone()

    meet = conn.execute("SELECT team1_id, team2_id FROM dual_meets WHERE id = ?", (meet_id,)).fetchone()
    team_ids = [meet["team1_id"], meet["team2_id"]]

    if row:
        athlete_ids = json.loads(row["athlete_ids_json"])
    else:
        athlete_ids = []

    # Fall back to default if the saved list is empty or all IDs are stale
    if not athlete_ids or not _fetch_athletes_by_ids(athlete_ids, conn):
        athlete_ids = get_default_athlete_order(team_ids, event_name, gender, conn)

    athletes = _fetch_athletes_by_ids(athlete_ids, conn)
    conn.close()
    return jsonify({"athletes": athletes, "athlete_ids": athlete_ids})


@app.route("/api/dual-meets/<int:meet_id>/event-order", methods=["POST"])
def set_dual_meet_event_order(meet_id):
    data = request.json
    gender = data.get("gender", "M")
    event_name = data.get("event")
    athlete_ids = data.get("athlete_ids", [])

    conn = get_db()
    conn.execute(
        """INSERT INTO dual_meet_event_orders (meet_id, event_name, gender, athlete_ids_json)
           VALUES (?, ?, ?, ?)
           ON CONFLICT(meet_id, event_name, gender) DO UPDATE SET athlete_ids_json = excluded.athlete_ids_json""",
        (meet_id, event_name, gender, json.dumps(athlete_ids))
    )
    conn.commit()

    # Return updated score totals
    totals = compute_dual_meet_total(meet_id, gender, conn)
    conn.close()
    return jsonify({"ok": True, "totals": totals})


@app.route("/api/dual-meets/<int:meet_id>/totals", methods=["GET"])
def get_dual_meet_totals(meet_id):
    gender = request.args.get("gender", "M")
    conn = get_db()
    totals = compute_dual_meet_total(meet_id, gender, conn)
    conn.close()
    return jsonify(totals)


# ---------------------------
# FINALS ROUTES
# ---------------------------

@app.route("/api/leagues/<int:league_id>/finals", methods=["GET"])
def get_finals(league_id):
    conn = get_db()
    row = conn.execute("SELECT id FROM finals WHERE league_id = ?", (league_id,)).fetchone()
    conn.close()
    if row:
        return jsonify({"id": row["id"]})
    return jsonify({"error": "Not found"}), 404


@app.route("/api/finals/<int:finals_id>/event-order", methods=["GET"])
def get_finals_event_order(finals_id):
    gender = request.args.get("gender", "M")
    event_name = request.args.get("event")

    conn = get_db()

    # For relay events in Finals, ensure a placeholder row exists for every team in the league.
    if event_name in RELAY_EVENTS:
        f_row = conn.execute("SELECT league_id FROM finals WHERE id = ?", (finals_id,)).fetchone()
        if f_row:
            teams = conn.execute("SELECT id FROM teams WHERE league_id = ?", (f_row["league_id"],)).fetchall()
            for t in teams:
                exists = conn.execute(
                    "SELECT id FROM athlete_prs WHERE team_id = ? AND event_name = ? AND gender = ?",
                    (t["id"], event_name, gender)
                ).fetchone()
                if not exists:
                    conn.execute(
                        """INSERT INTO athlete_prs (team_id, event_name, gender, athlete_name, grade, pr_time, pr_seconds)
                           VALUES (?, ?, ?, 'Relay Team', '', NULL, NULL)""",
                        (t["id"], event_name, gender)
                    )
            conn.commit()

    row = conn.execute(
        """SELECT athlete_ids_json FROM finals_event_orders
           WHERE finals_id = ? AND event_name = ? AND gender = ?""",
        (finals_id, event_name, gender)
    ).fetchone()

    athlete_ids = resolve_finals_athlete_ids(row["athlete_ids_json"], event_name, gender, conn) if row else []

    # Fall back to default if the list is empty or IDs are stale
    if not athlete_ids or not _fetch_athletes_by_ids(athlete_ids, conn):
        f_row = conn.execute("SELECT league_id FROM finals WHERE id = ?", (finals_id,)).fetchone()
        if f_row:
            teams = conn.execute("SELECT id FROM teams WHERE league_id = ?", (f_row["league_id"],)).fetchall()
            team_ids = [t["id"] for t in teams]
            athlete_ids = get_default_athlete_order(team_ids, event_name, gender, conn)
            configured = False
        else:
            configured = False
    else:
        configured = True

    athletes = _fetch_athletes_by_ids(athlete_ids, conn)
    conn.close()
    return jsonify({"athletes": athletes, "athlete_ids": athlete_ids, "configured": configured})


@app.route("/api/finals/<int:finals_id>/event-order", methods=["POST"])
def set_finals_event_order(finals_id):
    data = request.json
    gender = data.get("gender", "M")
    event_name = data.get("event")
    athlete_ids = data.get("athlete_ids", [])

    conn = get_db()
    # Convert integer IDs to name+team_id pairs for durable storage
    named = []
    for aid in athlete_ids:
        row = conn.execute(
            "SELECT athlete_name, team_id FROM athlete_prs WHERE id = ?", (aid,)
        ).fetchone()
        if row:
            named.append({"n": row["athlete_name"], "t": row["team_id"]})
    conn.execute(
        """INSERT INTO finals_event_orders (finals_id, event_name, gender, athlete_ids_json)
           VALUES (?, ?, ?, ?)
           ON CONFLICT(finals_id, event_name, gender) DO UPDATE SET athlete_ids_json = excluded.athlete_ids_json""",
        (finals_id, event_name, gender, json.dumps(named))
    )
    conn.commit()
    totals = compute_finals_total(finals_id, gender, conn)
    conn.close()
    return jsonify({"ok": True, "totals": totals})


@app.route("/api/finals/<int:finals_id>/available-athletes", methods=["GET"])
def get_finals_available_athletes(finals_id):
    gender = request.args.get("gender", "M")
    event_name = request.args.get("event")
    conn = get_db()
    finals_row = conn.execute("SELECT league_id FROM finals WHERE id = ?", (finals_id,)).fetchone()
    if not finals_row:
        conn.close()
        return jsonify({"error": "Not found"}), 404
    teams = conn.execute(
        "SELECT id FROM teams WHERE league_id = ?", (finals_row["league_id"],)
    ).fetchall()
    team_ids = [t["id"] for t in teams]
    athlete_ids = get_default_athlete_order(team_ids, event_name, gender, conn)
    athletes = _fetch_athletes_by_ids(athlete_ids, conn)
    conn.close()
    return jsonify({"athletes": athletes, "athlete_ids": athlete_ids})


@app.route("/api/finals/<int:finals_id>/totals", methods=["GET"])
def get_finals_totals(finals_id):
    gender = request.args.get("gender", "M")
    conn = get_db()
    totals = compute_finals_total(finals_id, gender, conn)
    conn.close()
    return jsonify(totals)


# ---------------------------
# STANDINGS ROUTE
# ---------------------------

@app.route("/api/leagues/<int:league_id>/standings", methods=["GET"])
def get_standings(league_id):
    include_projections = request.args.get("projections", "true") == "true"
    gender = request.args.get("gender", "M")

    conn = get_db()
    teams = conn.execute(
        "SELECT * FROM teams WHERE league_id = ? ORDER BY id", (league_id,)
    ).fetchall()
    meets = conn.execute(
        """SELECT dm.*, awm.name as actual_winner_male_name, awf.name as actual_winner_female_name
           FROM dual_meets dm
           LEFT JOIN teams awm ON dm.actual_winner_male_id = awm.id
           LEFT JOIN teams awf ON dm.actual_winner_female_id = awf.id
           WHERE dm.league_id = ?""", (league_id,)
    ).fetchall()
    finals_row = conn.execute("SELECT id FROM finals WHERE league_id = ?", (league_id,)).fetchone()

    team_map = {t["id"]: dict(t) for t in teams}

    # Initialize standings
    standings = {t["id"]: {
        "team_id": t["id"],
        "team_name": t["name"],
        "wins_confirmed": 0,
        "losses_confirmed": 0,
        "wins_projected": 0,
        "losses_projected": 0,
        "dual_pts_confirmed": 0,
        "dual_pts_projected": 0,
        "finals_pts_confirmed": 0,
        "finals_pts_projected": 0,
    } for t in teams}

    # Process dual meets
    for meet in meets:
        t1 = meet["team1_id"]
        t2 = meet["team2_id"]

        actual_winner_id_for_gender = meet["actual_winner_male_id"] if gender == "M" else meet["actual_winner_female_id"]

        if actual_winner_id_for_gender:
            # Confirmed result
            winner = actual_winner_id_for_gender
            loser = t2 if winner == t1 else t1
            standings[winner]["wins_confirmed"] += 1
            standings[winner]["dual_pts_confirmed"] += 1
            standings[loser]["losses_confirmed"] += 1
        elif include_projections:
            # Projected result from simulation
            totals = compute_dual_meet_total(meet["id"], gender, conn)
            if totals:
                winner = max(totals, key=totals.get)
                # Handle ties in projection: if scores are equal, no projected winner for standings
                score1 = totals.get(t1, 0)
                score2 = totals.get(t2, 0)
                if score1 > score2:
                    winner = t1
                    loser = t2
                elif score2 > score1:
                    winner = t2
                    loser = t1
                else: # Tie, no projected winner for standings
                    winner = None
                    loser = None

                if winner:
                    standings[winner]["wins_projected"] += 1
                    standings[winner]["dual_pts_projected"] += 1
                    standings[loser]["losses_projected"] += 1

    # Process finals
    if finals_row:
        finals_id = finals_row["id"]
        finals_totals = compute_finals_total(finals_id, gender, conn)

        if finals_totals and include_projections:
            ranked = sorted(finals_totals.items(), key=lambda x: x[1], reverse=True)
            for place, (tid, _) in enumerate(ranked, start=1):
                pts = FINALS_STANDING_POINTS.get(place, 0)
                standings[tid]["finals_pts_projected"] = pts

    conn.close()

    # Compute totals and sort
    result = []
    for tid, s in standings.items():
        confirmed_total = s["dual_pts_confirmed"] + s["finals_pts_confirmed"]
        projected_total = confirmed_total + s["dual_pts_projected"] + s["finals_pts_projected"]
        s["total_confirmed"] = confirmed_total
        s["total_projected"] = projected_total if include_projections else confirmed_total
        result.append(s)

    result.sort(key=lambda x: x["total_projected"], reverse=True)
    return jsonify(result)


# ---------------------------
# SCRAPE ROUTES
# ---------------------------

@app.route("/api/scrape/team", methods=["POST"])
def scrape_team_route():
    """Scrape all events for one team. Runs in background thread."""
    data = request.json
    team_id = data.get("team_id")
    athletic_net_id = data.get("athletic_net_id")
    gender = data.get("gender", "M")

    job_key = f"team_{team_id}_B"
    if scrape_status.get(job_key, {}).get("running"):
        return jsonify({"error": "Scrape already in progress"}), 409

    def run():
        scrape_status[job_key] = {"running": True, "message": "Starting..."}
        try:
            scrape_team(team_id, athletic_net_id, "B",
                        status_callback=lambda msg: scrape_status.update({job_key: {"running": True, "message": msg}}))
            scrape_status[job_key] = {"running": False, "message": "Done"}
        except Exception as e:
            scrape_status[job_key] = {"running": False, "message": f"Error: {e}"}

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"job_key": job_key, "message": "Scrape started"})


@app.route("/api/scrape/event", methods=["POST"])
def scrape_event_route():
    """Scrape a single event for all teams in a meet."""
    data = request.json
    meet_type = data.get("meet_type", "dual")  # "dual" or "finals"
    meet_id = data.get("meet_id")
    event_name = data.get("event_name")
    gender = data.get("gender", "M")

    conn = get_db()
    if meet_type == "dual":
        meet = conn.execute(
            """SELECT dm.*, t1.athletic_net_id as t1_anet, t2.athletic_net_id as t2_anet
               FROM dual_meets dm
               JOIN teams t1 ON dm.team1_id = t1.id
               JOIN teams t2 ON dm.team2_id = t2.id
               WHERE dm.id = ?""", (meet_id,)
        ).fetchone()
        team_ids = [meet["team1_id"], meet["team2_id"]]
        anet_ids = [meet["t1_anet"], meet["t2_anet"]]
    else:
        finals = conn.execute("SELECT league_id FROM finals WHERE id = ?", (meet_id,)).fetchone()
        teams = conn.execute(
            "SELECT id, athletic_net_id FROM teams WHERE league_id = ?", (finals["league_id"],)
        ).fetchall()
        team_ids = [t["id"] for t in teams]
        anet_ids = [t["athletic_net_id"] for t in teams]
    conn.close()

    job_key = f"event_{meet_type}_{meet_id}_{event_name}_{gender}"
    if scrape_status.get(job_key, {}).get("running"):
        return jsonify({"error": "Scrape already in progress"}), 409

    def run():
        scrape_status[job_key] = {"running": True, "message": f"Syncing {event_name}..."}
        try:
            scrape_event_for_teams(team_ids, anet_ids, event_name, gender)
            scrape_status[job_key] = {"running": False, "message": "Done"}
        except Exception as e:
            scrape_status[job_key] = {"running": False, "message": f"Error: {e}"}

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"job_key": job_key, "message": "Sync started"})


@app.route("/api/scrape/status/<path:job_key>", methods=["GET"])
def scrape_job_status(job_key):
    status = scrape_status.get(job_key, {"running": False, "message": "No job found"})
    return jsonify(status)


# ---------------------------
# ANET CREDENTIALS
# ---------------------------

@app.route("/api/anet-creds/status", methods=["GET"])
def anet_creds_status():
    return jsonify(get_creds_status())


@app.route("/api/anet-creds", methods=["POST"])
def set_anet_creds():
    data = request.json
    token = (data.get("token") or "").strip()
    cookies = (data.get("cookies") or "").strip()
    if not token or not cookies:
        return jsonify({"error": "Both token and cookies are required"}), 400
    save_creds(token, cookies)
    return jsonify({"ok": True})


# ---------------------------
# ATHLETE PR EDIT
# ---------------------------

@app.route("/api/athletes/<int:athlete_id>/pr", methods=["PATCH"])
def update_athlete_pr(athlete_id):
    data = request.json
    pr_time = (data.get("pr_time") or "").strip()
    if not pr_time:
        return jsonify({"error": "pr_time is required"}), 400
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT event_name FROM athlete_prs WHERE id = ?", (athlete_id,)
        ).fetchone()
        if not row:
            return jsonify({"error": "Athlete not found"}), 404
        if is_field_event(row["event_name"]):
            pr_seconds = parse_distance_to_inches(pr_time)
        else:
            pr_seconds = parse_time_to_seconds(pr_time)
        conn.execute(
            "UPDATE athlete_prs SET pr_time = ?, pr_seconds = ? WHERE id = ?",
            (pr_time, pr_seconds, athlete_id)
        )
        conn.commit()
        return jsonify({"ok": True, "pr_time": pr_time, "pr_seconds": pr_seconds})
    finally:
        conn.close()


# ---------------------------
# HELPERS
# ---------------------------

def _fetch_athletes_by_ids(athlete_ids, conn):
    """Return athlete dicts in the given ID order."""
    if not athlete_ids:
        return []
    result = []
    for aid in athlete_ids:
        row = conn.execute(
            """SELECT ap.id, ap.athlete_name, ap.grade, ap.pr_time, ap.pr_seconds,
                      ap.event_name, ap.gender, ap.team_id, ap.athletic_net_id,
                      t.name as team_name, t.logo_url as team_logo_url,
                      COALESCE(am.is_injured, 0) as is_injured
               FROM athlete_prs ap
               JOIN teams t ON ap.team_id = t.id
               LEFT JOIN athlete_metadata am ON ap.athletic_net_id = am.athletic_net_id
               WHERE ap.id = ?""",
            (aid,)
        ).fetchone()
        if row:
            result.append(dict(row))
    return result



# ---------------------------
# MEET SCRAPER ROUTES
# ---------------------------

@app.route("/api/meet-scraper/events", methods=["GET"])
def get_meet_events():
    """Return all scrapeable event names for the UI checkboxes."""
    return jsonify(ALL_EVENTS)


@app.route("/api/meet-scraper/run", methods=["POST"])
def run_meet_scraper():
    """Start a meet scrape in a background thread."""
    data = request.json
    meet_id         = data.get("meet_id", "").strip()
    gender          = data.get("gender", "M")
    selected_events = data.get("events", [])

    if not meet_id:
        return jsonify({"error": "Meet ID is required"}), 400
    if not selected_events:
        return jsonify({"error": "Select at least one event"}), 400

    job_key = f"meet_{meet_id}_{gender}"
    if meet_scrape_jobs.get(job_key, {}).get("running"):
        return jsonify({"error": "A scrape for this meet is already in progress"}), 409

    def run():
        meet_scrape_jobs[job_key] = {
            "running":  True,
            "message":  "Starting...",
            "progress": 0,
            "csv_data": None,
            "error":    None,
        }

        def status_cb(msg, pct=None):
            meet_scrape_jobs[job_key]["message"] = msg
            if pct is not None:
                meet_scrape_jobs[job_key]["progress"] = int(pct)

        try:
            csv_data, error = run_meet_scrape(
                meet_id, gender, selected_events, status_callback=status_cb
            )
        except Exception as e:
            csv_data, error = None, str(e)

        meet_scrape_jobs[job_key].update({
            "running":  False,
            "csv_data": csv_data,
            "error":    error,
            "message":  "Done!" if not error else f"Error: {error}",
            "progress": 100 if not error else meet_scrape_jobs[job_key]["progress"],
        })

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"job_key": job_key})


@app.route("/api/meet-scraper/status/<path:job_key>", methods=["GET"])
def meet_scraper_status(job_key):
    """Poll the status of a running or completed meet scrape job."""
    job = meet_scrape_jobs.get(job_key)
    if not job:
        return jsonify({"running": False, "message": "No job found",
                        "progress": 0, "ready": False, "error": "Job not found"})
    return jsonify({
        "running":  job["running"],
        "message":  job["message"],
        "progress": job["progress"],
        "ready":    job["csv_data"] is not None and not job["running"],
        "error":    job["error"],
    })


@app.route("/api/meet-scraper/download/<path:job_key>", methods=["GET"])
def meet_scraper_download(job_key):
    """Download the finished CSV."""
    job = meet_scrape_jobs.get(job_key)
    if not job or not job.get("csv_data"):
        return jsonify({"error": "No data available"}), 404
    return Response(
        job["csv_data"],
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{job_key}.csv"'},
    )


# ---------------------------
# COLLEGE SCRAPER ROUTES
# ---------------------------

@app.route("/api/college-scraper/events", methods=["GET"])
def get_college_events():
    """Return all scrapeable event names for the college scraper UI."""
    return jsonify(COLLEGE_EVENTS)


@app.route("/api/college-scraper/run", methods=["POST"])
def run_college_scraper():
    """Start a college XC scrape in a background thread."""
    data = request.json
    team_ids        = [t.strip() for t in data.get("team_ids", []) if str(t).strip()]
    gender          = data.get("gender", "M")
    selected_events = data.get("events", [])

    if not team_ids:
        return jsonify({"error": "At least one Team ID is required"}), 400
    if not selected_events:
        return jsonify({"error": "Select at least one event"}), 400

    job_key = f"college_{'_'.join(team_ids)}_{gender}"
    if college_scrape_jobs.get(job_key, {}).get("running"):
        return jsonify({"error": "A scrape for these teams is already in progress"}), 409

    def run():
        college_scrape_jobs[job_key] = {
            "running":  True,
            "message":  "Starting...",
            "progress": 0,
            "csv_data": None,
            "error":    None,
        }

        def status_cb(msg, pct=None):
            college_scrape_jobs[job_key]["message"] = msg
            if pct is not None:
                college_scrape_jobs[job_key]["progress"] = int(pct)

        try:
            csv_data, error = run_college_scrape(
                team_ids, gender, selected_events, status_callback=status_cb
            )
        except Exception as e:
            csv_data, error = None, str(e)

        college_scrape_jobs[job_key].update({
            "running":  False,
            "csv_data": csv_data,
            "error":    error,
            "message":  "Done!" if not error else f"Error: {error}",
            "progress": 100 if not error else college_scrape_jobs[job_key]["progress"],
        })

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"job_key": job_key})


@app.route("/api/college-scraper/status/<path:job_key>", methods=["GET"])
def college_scraper_status(job_key):
    """Poll the status of a running or completed college scrape job."""
    job = college_scrape_jobs.get(job_key)
    if not job:
        return jsonify({"running": False, "message": "No job found",
                        "progress": 0, "ready": False, "error": "Job not found"})
    return jsonify({
        "running":  job["running"],
        "message":  job["message"],
        "progress": job["progress"],
        "ready":    job["csv_data"] is not None and not job["running"],
        "error":    job["error"],
    })


@app.route("/api/college-scraper/download/<path:job_key>", methods=["GET"])
def college_scraper_download(job_key):
    """Download the finished CSV."""
    job = college_scrape_jobs.get(job_key)
    if not job or not job.get("csv_data"):
        return jsonify({"error": "No data available"}), 404
    return Response(
        job["csv_data"],
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{job_key}.csv"'},
    )


# ---------------------------
# XC RECRUITER ROUTES
# ---------------------------

@app.route("/api/xc-scraper/run", methods=["POST"])
def run_xc_scraper():
    data     = request.json
    team_ids = [str(t).strip() for t in data.get("team_ids", []) if str(t).strip()]
    gender   = data.get("gender", "M")

    if not team_ids:
        return jsonify({"error": "At least one team ID is required"}), 400

    job_key = f"xc_{'_'.join(team_ids)}_{gender}"
    if xc_scrape_jobs.get(job_key, {}).get("running"):
        return jsonify({"error": "A scrape for these teams is already in progress"}), 409

    def run():
        xc_scrape_jobs[job_key] = {
            "running":  True,
            "message":  "Starting...",
            "progress": 0,
            "csv_data": None,
            "error":    None,
        }

        def status_cb(msg, pct=None):
            xc_scrape_jobs[job_key]["message"] = msg
            if pct is not None:
                xc_scrape_jobs[job_key]["progress"] = int(pct)

        try:
            csv_data, error = run_xc_scrape(team_ids, gender, status_callback=status_cb)
        except Exception as e:
            csv_data, error = None, str(e)

        xc_scrape_jobs[job_key].update({
            "running":  False,
            "csv_data": csv_data,
            "error":    error,
            "message":  "Done!" if not error else f"Error: {error}",
            "progress": 100 if not error else xc_scrape_jobs[job_key]["progress"],
        })

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"job_key": job_key})


@app.route("/api/xc-scraper/status/<path:job_key>", methods=["GET"])
def xc_scraper_status(job_key):
    job = xc_scrape_jobs.get(job_key)
    if not job:
        return jsonify({"running": False, "message": "No job found",
                        "progress": 0, "ready": False, "error": "Job not found"})
    return jsonify({
        "running":  job["running"],
        "message":  job["message"],
        "progress": job["progress"],
        "ready":    job["csv_data"] is not None and not job["running"],
        "error":    job["error"],
    })


@app.route("/api/xc-scraper/download/<path:job_key>", methods=["GET"])
def xc_scraper_download(job_key):
    job = xc_scrape_jobs.get(job_key)
    if not job or not job.get("csv_data"):
        return jsonify({"error": "No data available"}), 404
    return Response(
        job["csv_data"],
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="xc_{job_key}.csv"'},
    )


# ---------------------------
# XC MEET SIMULATOR ROUTES
# ---------------------------

@app.route("/api/xc/conferences", methods=["GET"])
def xc_list_conferences():
    conn = get_db()
    rows = conn.execute("SELECT * FROM xc_conferences ORDER BY created_at DESC").fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@app.route("/api/xc/conferences", methods=["POST"])
def xc_create_conference():
    data = request.json
    name = (data.get("name") or "").strip()
    leagues = data.get("leagues") or []
    if not name:
        return jsonify({"error": "Conference name required"}), 400
    if not leagues:
        return jsonify({"error": "At least one league required"}), 400

    conn = get_db()
    try:
        cur = conn.execute("INSERT INTO xc_conferences (name) VALUES (?)", (name,))
        conf_id = cur.lastrowid
        for lg in leagues:
            lg_name = (lg.get("name") or "").strip()
            if not lg_name:
                return jsonify({"error": "Each league needs a name"}), 400
            cur2 = conn.execute(
                "INSERT INTO xc_leagues (conference_id, name) VALUES (?, ?)", (conf_id, lg_name)
            )
            league_id = cur2.lastrowid
            for t in lg.get("teams") or []:
                anet_id = str(t.get("id") or "").strip()
                if not anet_id:
                    continue
                conn.execute(
                    "INSERT INTO xc_teams (league_id, name, athletic_net_id) VALUES (?,?,?)",
                    (league_id, f"Team {anet_id}", anet_id),
                )
        conn.commit()

        # Collect all team IDs for auto-sync (fetch before closing conn)
        all_teams = [
            (row["id"], row["athletic_net_id"])
            for row in conn.execute(
                """SELECT xt.id, xt.athletic_net_id FROM xc_teams xt
                   JOIN xc_leagues xl ON xt.league_id = xl.id
                   WHERE xl.conference_id = ?""",
                (conf_id,),
            ).fetchall()
        ]

        def run_all_syncs(teams):
            for i, (team_id, anet_id) in enumerate(teams):
                job_key = f"xcteam_{team_id}"
                xcsim_sync_jobs[job_key] = {"running": True, "message": "Syncing...", "count": 0, "error": None}
                try:
                    count, error = scrape_xc_team_for_sim(team_id, anet_id)
                except Exception as e:
                    count, error = 0, str(e)

                xcsim_sync_jobs[job_key] = {
                    "running": False,
                    "message": "Done" if not error else error,
                    "count": count,
                    "error": error,
                }
                if i < len(teams) - 1:
                    time.sleep(random.uniform(1.0, 2.0))

        threading.Thread(target=run_all_syncs, args=(all_teams,), daemon=True).start()

        return jsonify({"id": conf_id, "name": name}), 201
    finally:
        conn.close()


@app.route("/api/xc/conferences/<int:conf_id>", methods=["GET"])
def xc_get_conference(conf_id):
    conn = get_db()
    conf = conn.execute("SELECT * FROM xc_conferences WHERE id = ?", (conf_id,)).fetchone()
    if not conf:
        conn.close()
        return jsonify({"error": "Not found"}), 404
    leagues = conn.execute(
        "SELECT * FROM xc_leagues WHERE conference_id = ? ORDER BY id", (conf_id,)
    ).fetchall()
    result = {"id": conf["id"], "name": conf["name"], "leagues": []}
    for lg in leagues:
        teams = conn.execute(
            "SELECT * FROM xc_teams WHERE league_id = ? ORDER BY id", (lg["id"],)
        ).fetchall()
        league_data = {"id": lg["id"], "name": lg["name"], "teams": []}
        for t in teams:
            athletes_m = conn.execute(
                """SELECT xa.*, COALESCE(am.is_injured, 0) as is_injured
                   FROM xc_athletes xa
                   LEFT JOIN athlete_metadata am ON xa.athletic_net_id = am.athletic_net_id
                   WHERE xa.team_id = ? AND xa.gender = 'M'
                   ORDER BY xa.three_mile_seconds ASC""",
                (t["id"],),
            ).fetchall()
            athletes_f = conn.execute(
                """SELECT xa.*, COALESCE(am.is_injured, 0) as is_injured
                   FROM xc_athletes xa
                   LEFT JOIN athlete_metadata am ON xa.athletic_net_id = am.athletic_net_id
                   WHERE xa.team_id = ? AND xa.gender = 'F'
                   ORDER BY xa.three_mile_seconds ASC""",
                (t["id"],),
            ).fetchall()
            league_data["teams"].append({
                "id": t["id"],
                "name": t["name"],
                "athletic_net_id": t["athletic_net_id"],
                "logo_url": t["logo_url"],
                "athletes": {
                    "M": [dict(a) for a in athletes_m],
                    "F": [dict(a) for a in athletes_f],
                },
            })
        result["leagues"].append(league_data)
    conn.close()
    return jsonify(result)


@app.route("/api/xc/conferences/<int:conf_id>", methods=["DELETE"])
def xc_delete_conference(conf_id):
    conn = get_db()
    try:
        leagues = conn.execute(
            "SELECT id FROM xc_leagues WHERE conference_id = ?", (conf_id,)
        ).fetchall()
        for lg in leagues:
            teams = conn.execute(
                "SELECT id FROM xc_teams WHERE league_id = ?", (lg["id"],)
            ).fetchall()
            for t in teams:
                conn.execute("DELETE FROM xc_athletes WHERE team_id = ?", (t["id"],))
            conn.execute("DELETE FROM xc_teams WHERE league_id = ?", (lg["id"],))
        conn.execute("DELETE FROM xc_leagues WHERE conference_id = ?", (conf_id,))
        conn.execute("DELETE FROM xc_placements WHERE conference_id = ?", (conf_id,))
        conn.execute("DELETE FROM xc_conferences WHERE id = ?", (conf_id,))
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


@app.route("/api/xc/conferences/<int:conf_id>/placements", methods=["GET"])
def xc_get_placements(conf_id):
    meet_type = request.args.get("meet_type", "preview")
    gender = request.args.get("gender", "M")
    conn = get_db()
    row = conn.execute(
        "SELECT athlete_ids_json FROM xc_placements WHERE conference_id=? AND meet_type=? AND gender=?",
        (conf_id, meet_type, gender),
    ).fetchone()
    conn.close()
    if row:
        return jsonify({"athlete_ids": json.loads(row["athlete_ids_json"]), "is_default": False})
    return jsonify({"athlete_ids": None, "is_default": True})


@app.route("/api/xc/conferences/<int:conf_id>/placements", methods=["POST"])
def xc_save_placements(conf_id):
    data = request.json
    meet_type = data.get("meet_type", "preview")
    gender = data.get("gender", "M")
    athlete_ids = data.get("athlete_ids", [])
    conn = get_db()
    conn.execute(
        """INSERT INTO xc_placements (conference_id, meet_type, gender, athlete_ids_json)
           VALUES (?,?,?,?)
           ON CONFLICT(conference_id, meet_type, gender) DO UPDATE SET athlete_ids_json=excluded.athlete_ids_json""",
        (conf_id, meet_type, gender, json.dumps(athlete_ids)),
    )
    conn.commit()
    conn.close()
    return jsonify({"ok": True})


@app.route("/api/xc/conferences/<int:conf_id>/placements", methods=["DELETE"])
def xc_reset_placements(conf_id):
    meet_type = request.args.get("meet_type", "preview")
    gender = request.args.get("gender", "M")
    conn = get_db()
    conn.execute(
        "DELETE FROM xc_placements WHERE conference_id=? AND meet_type=? AND gender=?",
        (conf_id, meet_type, gender),
    )
    conn.commit()
    conn.close()
    return jsonify({"ok": True})


@app.route("/api/xc/teams/<int:xc_team_id>/sync", methods=["POST"])
def xc_team_sync(xc_team_id):
    conn = get_db()
    team = conn.execute(
        "SELECT athletic_net_id FROM xc_teams WHERE id = ?", (xc_team_id,)
    ).fetchone()
    conn.close()
    if not team:
        return jsonify({"error": "Team not found"}), 404

    anet_id = team["athletic_net_id"]
    job_key = f"xcteam_{xc_team_id}"

    if xcsim_sync_jobs.get(job_key, {}).get("running"):
        return jsonify({"error": "Sync already in progress"}), 409

    def run():
        xcsim_sync_jobs[job_key] = {"running": True, "message": "Syncing...", "count": 0, "error": None}
        try:
            count, error = scrape_xc_team_for_sim(xc_team_id, anet_id)
        except Exception as e:
            count, error = 0, str(e)

        xcsim_sync_jobs[job_key] = {
            "running": False,
            "message": "Done" if not error else error,
            "count": count,
            "error": error,
        }

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"job_key": job_key})


@app.route("/api/xc/sync/status/<path:job_key>", methods=["GET"])
def xc_sync_status(job_key):
    job = xcsim_sync_jobs.get(job_key)
    if not job:
        return jsonify({"running": False, "message": "No job found", "count": 0, "error": None})
    return jsonify(job)


@app.route("/api/xc/athletes/<int:athlete_id>", methods=["PATCH"])
def xc_update_athlete_pr(athlete_id):
    data = request.json
    seconds = data.get("three_mile_seconds")
    if seconds is None:
        return jsonify({"error": "three_mile_seconds required"}), 400
    try:
        seconds = float(seconds)
    except (TypeError, ValueError):
        return jsonify({"error": "Invalid value"}), 400
    conn = get_db()
    try:
        conn.execute(
            "UPDATE xc_athletes SET three_mile_seconds = ? WHERE id = ?", (seconds, athlete_id)
        )
        conn.commit()
        return jsonify({"ok": True, "three_mile_seconds": seconds})
    finally:
        conn.close()


@app.route("/api/athlete-metadata/<int:athletic_net_id>", methods=["GET", "PATCH"])
def athlete_metadata(athletic_net_id):
    conn = get_db()
    try:
        if request.method == "GET":
            row = conn.execute(
                "SELECT notes, is_injured FROM athlete_metadata WHERE athletic_net_id = ?",
                (athletic_net_id,)
            ).fetchone()
            return jsonify({"notes": row["notes"] if row else "", "is_injured": row["is_injured"] if row else 0})
        data = request.json or {}
        existing = conn.execute(
            "SELECT notes, is_injured FROM athlete_metadata WHERE athletic_net_id = ?",
            (athletic_net_id,)
        ).fetchone()
        notes      = data["notes"]      if "notes"      in data else (existing["notes"]      if existing else "")
        is_injured = data["is_injured"] if "is_injured" in data else (existing["is_injured"] if existing else 0)
        conn.execute(
            """INSERT INTO athlete_metadata (athletic_net_id, notes, is_injured) VALUES (?, ?, ?)
               ON CONFLICT(athletic_net_id) DO UPDATE SET notes = excluded.notes, is_injured = excluded.is_injured""",
            (athletic_net_id, notes, is_injured)
        )
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


@app.route("/api/xc/teams/<int:xc_team_id>", methods=["PATCH"])
def xc_update_team(xc_team_id):
    data = request.json
    league_id = data.get("league_id")
    if not league_id:
        return jsonify({"error": "league_id required"}), 400
    conn = get_db()
    try:
        conn.execute("UPDATE xc_teams SET league_id = ? WHERE id = ?", (league_id, xc_team_id))
        conn.commit()
        return jsonify({"ok": True})
    finally:
        conn.close()


@app.route("/api/xc/conferences/<int:conf_id>/score-overrides", methods=["GET", "POST"])
def xc_score_overrides(conf_id):
    if request.method == "GET":
        gender = request.args.get("gender")
        conn = get_db()
        try:
            row = conn.execute(
                "SELECT scores_json FROM xc_score_overrides WHERE conference_id = ? AND gender = ?",
                (conf_id, gender),
            ).fetchone()
            return jsonify({"scores": json.loads(row["scores_json"]) if row else {}})
        finally:
            conn.close()
    else:
        data = request.json
        gender = data.get("gender")
        scores = data.get("scores", {})
        conn = get_db()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO xc_score_overrides (conference_id, gender, scores_json) VALUES (?,?,?)",
                (conf_id, gender, json.dumps(scores)),
            )
            conn.commit()
            return jsonify({"ok": True})
        finally:
            conn.close()


if __name__ == "__main__":
    try:
        proc = subprocess.Popen(
            ["caddy", "run", "--config", "caddyfile"],
            stderr=subprocess.PIPE, text=True
        )
        time.sleep(1)
        if proc.poll() is not None:
            err = proc.stderr.read()
            if "bind: Only one usage of each socket address" in err:
                print("Caddy port 2019 already in use — stopping existing instance and retrying...")
                subprocess.run(["taskkill", "/F", "/IM", "caddy.exe"], capture_output=True)
                time.sleep(5)
                subprocess.Popen(["caddy", "run", "--config", "caddyfile"])
            else:
                print(f"Warning: Caddy exited unexpectedly: {err.strip()}")
    except FileNotFoundError:
        print("Warning: 'caddy' not found on PATH — reverse proxy not started.")
    app.run(debug=False, host="0.0.0.0", port=5000)