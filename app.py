import json
import time
import random
import threading
from flask import Flask, jsonify, request, render_template
from database import (
    init_db, get_db,
    get_default_athlete_order,
    get_events_for_gender,
    compute_dual_meet_total, compute_finals_total,
    DUAL_MEET_POINTS, FINALS_POINTS, FINALS_STANDING_POINTS
)
from scraper import scrape_team, scrape_event_for_teams
from database import is_field_event
from itertools import combinations

app = Flask(__name__)
init_db()

# Track active scrape jobs so we can report status
scrape_status = {}  # key -> {"running": bool, "message": str}

# ---------------------------
# PAGES
# ---------------------------

@app.route("/")
def index():
    return render_template("index.html")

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
                  t1.name as team1_name, t1.athletic_net_id as team1_anet_id,
                  t2.name as team2_name, t2.athletic_net_id as team2_anet_id,
                  aw.name as actual_winner_name
           FROM dual_meets dm
           JOIN teams t1 ON dm.team1_id = t1.id
           JOIN teams t2 ON dm.team2_id = t2.id
           LEFT JOIN teams aw ON dm.actual_winner_id = aw.id
           WHERE dm.league_id = ?
           ORDER BY dm.id""",
        (league_id,)
    ).fetchall()
    conn.close()
    return jsonify([dict(m) for m in meets])


@app.route("/api/dual-meets/<int:meet_id>/winner", methods=["POST"])
def set_dual_meet_winner(meet_id):
    data = request.json
    winner_id = data.get("winner_id")  # None to clear
    conn = get_db()
    conn.execute(
        "UPDATE dual_meets SET actual_winner_id = ? WHERE id = ?",
        (winner_id, meet_id)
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

    if row:
        athlete_ids = json.loads(row["athlete_ids_json"])
    else:
        # Auto-generate default order from PRs (sorted fastest to slowest)
        meet = conn.execute("SELECT team1_id, team2_id FROM dual_meets WHERE id = ?", (meet_id,)).fetchone()
        athlete_ids = get_default_athlete_order(
            [meet["team1_id"], meet["team2_id"]], event_name, gender, conn
        )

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
    row = conn.execute(
        """SELECT athlete_ids_json FROM finals_event_orders
           WHERE finals_id = ? AND event_name = ? AND gender = ?""",
        (finals_id, event_name, gender)
    ).fetchone()

    if row:
        athlete_ids = json.loads(row["athlete_ids_json"])
    else:
        # Get all teams in this league
        finals_row = conn.execute(
            "SELECT league_id FROM finals WHERE id = ?", (finals_id,)
        ).fetchone()
        teams = conn.execute(
            "SELECT id FROM teams WHERE league_id = ?", (finals_row["league_id"],)
        ).fetchall()
        team_ids = [t["id"] for t in teams]
        athlete_ids = get_default_athlete_order(team_ids, event_name, gender, conn)

    athletes = _fetch_athletes_by_ids(athlete_ids, conn)
    conn.close()
    return jsonify({"athletes": athletes, "athlete_ids": athlete_ids})


@app.route("/api/finals/<int:finals_id>/event-order", methods=["POST"])
def set_finals_event_order(finals_id):
    data = request.json
    gender = data.get("gender", "M")
    event_name = data.get("event")
    athlete_ids = data.get("athlete_ids", [])

    conn = get_db()
    conn.execute(
        """INSERT INTO finals_event_orders (finals_id, event_name, gender, athlete_ids_json)
           VALUES (?, ?, ?, ?)
           ON CONFLICT(finals_id, event_name, gender) DO UPDATE SET athlete_ids_json = excluded.athlete_ids_json""",
        (finals_id, event_name, gender, json.dumps(athlete_ids))
    )
    conn.commit()
    totals = compute_finals_total(finals_id, gender, conn)
    conn.close()
    return jsonify({"ok": True, "totals": totals})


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
        "SELECT * FROM dual_meets WHERE league_id = ?", (league_id,)
    ).fetchall()
    finals_row = conn.execute(
        "SELECT id FROM finals WHERE league_id = ?", (league_id,)
    ).fetchone()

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

        if meet["actual_winner_id"]:
            # Confirmed result
            winner = meet["actual_winner_id"]
            loser = t2 if winner == t1 else t1
            standings[winner]["wins_confirmed"] += 1
            standings[winner]["dual_pts_confirmed"] += 1
            standings[loser]["losses_confirmed"] += 1
        elif include_projections:
            # Projected result from simulation
            totals = compute_dual_meet_total(meet["id"], gender, conn)
            if totals:
                winner = max(totals, key=totals.get)
                loser = t2 if winner == t1 else t1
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
                      ap.event_name, ap.gender, ap.team_id, t.name as team_name
               FROM athlete_prs ap JOIN teams t ON ap.team_id = t.id
               WHERE ap.id = ?""",
            (aid,)
        ).fetchone()
        if row:
            result.append(dict(row))
    return result


if __name__ == "__main__":
    app.run(debug=False, host="0.0.0.0", port=5000)