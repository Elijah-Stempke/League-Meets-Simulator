import csv
import io
import time
import random

from scraper import _api_get, load_creds, refresh_token_if_needed

from config import xc_season as SEASON


def run_xc_scrape(team_ids, gender, status_callback=None):
    """
    For each team, fetch XC season bests and output athletes who have both
    a 5000m and 3-mile PB. Times are taken directly from SortValue (already seconds).

    Args:
        team_ids:        list of Athletic.net team ID strings
        gender:          "M" or "F"
        status_callback: fn(message, pct=None)

    Returns:
        (csv_string, error_message) — one will be None
    """
    def cb(msg, pct=None):
        if status_callback:
            status_callback(msg, pct)

    creds = load_creds()
    refresh_token_if_needed(creds)

    rows = []
    total = len(team_ids)

    for i, team_id in enumerate(team_ids):
        team_id = str(team_id).strip()
        pct = int(5 + (i / total) * 88)
        cb(f"Fetching team {team_id} ({i + 1}/{total})...", pct)

        try:
            data = _api_get(
                "/api/v1/TeamHome/GetSeasonBest",
                {"teamId": team_id, "seasonId": SEASON},
                creds,
            )
        except Exception as e:
            cb(f"  Error fetching team {team_id}: {e}")
            continue

        # Response may be a dict wrapper or a bare list
        if isinstance(data, list):
            results = data
            team_name = _fetch_team_name(team_id, creds) or f"Team {team_id}"
        else:
            results = data.get("results") or data.get("Results") or []
            team_name = (
                data.get("teamName") or data.get("TeamName")
                or _fetch_team_name(team_id, creds)
                or f"Team {team_id}"
            )

        team_url  = f"https://www.athletic.net/team/{team_id}/cross-country/{SEASON}/season-bests"
        team_link = f'=HYPERLINK("{team_url}", "{team_name}")'

        # Group results by athlete, collecting 5000m and 3-mile SortValues
        athletes = {}
        for r in results:
            aid = r.get("IDAthlete")
            if not aid:
                continue
            if r.get("GenderID") != gender:
                continue

            dist  = r.get("Distance")
            units = r.get("Units", "")
            sort_val = r.get("SortValue")
            if sort_val is None:
                continue

            if aid not in athletes:
                first = r.get("FirstName", "")
                last  = r.get("LastName", "")
                athletes[aid] = {
                    "name":   f"{first} {last}".strip(),
                    "grade":  r.get("ShortDesc", ""),
                    "gender": r.get("GenderDisplay", gender),
                }

            if dist == 5000 and units == "Meters":
                athletes[aid]["5000m"] = sort_val
            elif dist == 3 and units == "Miles":
                athletes[aid]["3mile"] = sort_val

        for aid, info in athletes.items():
            if "5000m" not in info or "3mile" not in info:
                continue
            athlete_url  = f"https://www.athletic.net/athlete/{aid}/cross-country/all"
            athlete_link = f'=HYPERLINK("{athlete_url}", "{info["name"]}")'
            rows.append([
                athlete_link,
                team_link,
                info["gender"],
                info["grade"],
                info["5000m"],
                info["3mile"],
            ])

        if i < total - 1:
            time.sleep(random.uniform(0.3, 0.8))

    if not rows:
        return None, "No athletes found with both a 5000m and 3-mile PB."

    cb("Building CSV...", 97)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Athlete", "Team", "Gender", "Grade", "5000m PB (sec)", "3-Mile PB (sec)"])
    writer.writerows(rows)
    cb("Done!", 100)
    return out.getvalue(), None


def is_senior(grade):
    return grade in ("SR", "12")


def scrape_xc_team_for_sim(xc_team_id, athletic_net_id, status_callback=None):
    """
    Fetch team info (name + logo) then all 3-mile season bests (both genders),
    saving the full roster to xc_athletes ordered by time.
    Returns (total_athlete_count, error_message).
    """
    from database import get_db

    creds = load_creds()
    refresh_token_if_needed(creds)

    # Always pull name + logo from TeamNav first — it's the reliable source
    team_name, logo_url = _fetch_team_info(str(athletic_net_id), creds)

    try:
        data = _api_get(
            "/api/v1/TeamHome/GetSeasonBest",
            {"teamId": str(athletic_net_id), "seasonId": SEASON},
            creds,
        )
    except Exception as e:
        return 0, str(e)

    results = data if isinstance(data, list) else (data.get("results") or data.get("Results") or [])

    conn = get_db()
    try:
        if team_name or logo_url:
            conn.execute(
                "UPDATE xc_teams SET name = COALESCE(?, name), logo_url = COALESCE(?, logo_url) WHERE id = ?",
                (team_name, logo_url, xc_team_id),
            )

        total = 0
        for gender in ("M", "F"):
            athletes = {}
            for r in results:
                if r.get("GenderID") != gender:
                    continue
                if r.get("Distance") != 3 or r.get("Units", "") != "Miles":
                    continue
                sort_val = r.get("SortValue")
                if sort_val is None:
                    continue
                aid = r.get("IDAthlete")
                if not aid:
                    continue
                first = r.get("FirstName", "")
                last = r.get("LastName", "")
                athletes[aid] = {
                    "name": f"{first} {last}".strip(),
                    "grade": r.get("ShortDesc", ""),
                    "three_mile_seconds": sort_val,
                    "athletic_net_id": aid,
                }

            all_sorted = sorted(athletes.values(), key=lambda a: a["three_mile_seconds"])

            conn.execute(
                "DELETE FROM xc_athletes WHERE team_id = ? AND gender = ?",
                (xc_team_id, gender),
            )
            for a in all_sorted:
                conn.execute(
                    "INSERT INTO xc_athletes (team_id, gender, name, grade, three_mile_seconds, athletic_net_id) VALUES (?,?,?,?,?,?)",
                    (xc_team_id, gender, a["name"], a["grade"], a["three_mile_seconds"], a.get("athletic_net_id")),
                )
            total += len(all_sorted)

        conn.commit()
    finally:
        conn.close()

    return total, None


def _fetch_team_info(team_id, creds):
    """Return (name, logo_url) from the TeamNav endpoint."""
    try:
        nav = _api_get(
            "/api/v1/TeamNav/Team",
            {"team": team_id, "sport": "xc", "season": SEASON},
            creds,
        )
        team = nav.get("team") or {}
        name = team.get("Name") or team.get("TeamName")
        mascot = team.get("MascotUrl") or ""
        if mascot.startswith("//"):
            mascot = "https:" + mascot
        return name, mascot or None
    except Exception:
        return None, None


def _fetch_team_name(team_id, creds):
    """Kept for backward compat — used by run_xc_scrape."""
    name, _ = _fetch_team_info(team_id, creds)
    return name
