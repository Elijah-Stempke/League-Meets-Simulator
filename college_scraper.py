"""
College XC Scraper for athletic.net

Given one or more college team IDs, pulls each team's cross-country roster and
then every athlete's HIGH SCHOOL personal bests for the selected events,
returning a CSV.

Uses athletic.net's internal JSON API (same transport as scraper.py) instead of
driving a headless browser, so a full team takes seconds rather than minutes.

Two endpoints do the work:
  TeamHome/GetAthletes          -> the college roster (athlete IDs + gender)
  AthleteBio/GetAthleteBioData  -> one athlete's results, filtered to HS level
"""

import io
import re
import csv
import json
import time
import base64
import random

from scraper import _api_get, _clean_result, load_creds, refresh_token_if_needed
from database import is_field_event

from config import xc_season as COLLEGE_XC_SEASON

# Events that come from the XC bio (sport=xc) rather than the track bio
XC_EVENTS = {"3 Mile XC", "5000m XC"}

# Full event list exposed to the UI
COLLEGE_EVENTS = [
    "100m",
    "200m",
    "400m",
    "800m",
    "1600m",
    "3200m",
    "110m Hurdles",
    "100m Hurdles",
    "300m Hurdles",
    "Shot Put",
    "Discus",
    "High Jump",
    "Long Jump",
    "Triple Jump",
    "3 Mile XC",
    "5000m XC",
]

# athletic.net EventID per track & field event. Only the distance events are
# confirmed so far; fill the rest in as their IDs are captured from the API.
# Any event left as None is skipped and reported, never silently blanked.
TF_EVENT_IDS = {
    "800m":         4,
    "1600m":        52,
    "3200m":        60,
    "100m":         None,
    "200m":         None,
    "400m":         None,
    "110m Hurdles": None,
    "100m Hurdles": None,
    "300m Hurdles": None,
    "Shot Put":     None,
    "Discus":       None,
    "High Jump":    None,
    "Long Jump":    None,
    "Triple Jump":  None,
}

# XC results carry no EventID — they're matched on race distance in meters.
XC_EVENT_DISTANCES = {
    "3 Mile XC": 4828,   # 3 miles
    "5000m XC":  5000,
}

# level=4 restricts GetAthleteBioData to high-school results, which is exactly
# the filter the old scraper got by visiting the /high-school page.
_HS_LEVEL = 4

_JWT_RE = re.compile(r"^eyJ[\w-]+\.[\w-]+\.[\w-]+$")


# ---------------------------------------------------------------------------
# RESPONSE SHAPE HELPERS
#
# The envelope keys on these endpoints aren't stable across sports, so lists
# are located by their shape rather than by a guessed key name. Guessing wrong
# would return zero results with no error, which is the failure mode we're
# specifically trying to avoid.
# ---------------------------------------------------------------------------

def _find_list_with(payload, *required_keys):
    """
    Return every list in the payload whose entries carry all of required_keys,
    concatenated. Identifies data by shape so an unexpected envelope key can't
    silently produce an empty result.
    """
    if isinstance(payload, list):
        lists = [payload]
    elif isinstance(payload, dict):
        lists = [v for v in payload.values() if isinstance(v, list)]
    else:
        return []

    out = []
    for lst in lists:
        if lst and isinstance(lst[0], dict) and all(k in lst[0] for k in required_keys):
            out.extend(lst)
    return out


def _find_athlete_list(payload):
    """Locate the roster array in a GetAthletes response."""
    return _find_list_with(payload, "ID", "Name")


def _find_season_best_list(payload):
    """Locate the result array in a GetSeasonBest response."""
    return _find_list_with(payload, "IDAthlete")


def _find_results_list(payload):
    """Locate the result objects in a GetAthleteBioData response."""
    return _find_list_with(payload, "IDResult")


def _team_name_from(payload):
    if isinstance(payload, dict):
        return (payload.get("teamName") or payload.get("TeamName") or "").strip() or None
    return None


def _collect_jwts(obj, depth=0, found=None):
    """Gather every JWT-looking string in a nested response."""
    if found is None:
        found = []
    if depth > 5:
        return found
    if isinstance(obj, str):
        if _JWT_RE.match(obj):
            found.append(obj)
    elif isinstance(obj, dict):
        for value in obj.values():
            _collect_jwts(value, depth + 1, found)
    elif isinstance(obj, list):
        for value in obj[:30]:
            _collect_jwts(value, depth + 1, found)
    return found


# ---------------------------------------------------------------------------
# MARK FORMATTING
# ---------------------------------------------------------------------------

# A time with no fractional part: "52", "16:32", "1:02:33".
_TIME_NO_DECIMAL = re.compile(r"^\d+(?::\d{2})*$")


def _format_mark(raw, event):
    """
    Turn an API Result string into the mark written to the CSV.

    Strips timing-suffix letters ("9:03.57a" -> "9:03.57"), then forces a
    decimal onto whole-second times ("16:32" -> "16:32.0") so the column parses
    consistently in a spreadsheet. Field marks are left alone — feet/inches
    notation isn't a decimal quantity.
    """
    mark = _clean_result(raw or "")
    if not mark or is_field_event(event):
        return mark
    return f"{mark}.0" if _TIME_NO_DECIMAL.match(mark) else mark


def _jwt_team_id(token):
    """Return the teamId claim from a jwtTeamHome token, or None."""
    try:
        payload_b64 = token.split(".")[1]
        payload_b64 += "=" * (-len(payload_b64) % 4)
        return json.loads(base64.b64decode(payload_b64)).get("teamId")
    except Exception:
        return None


# ---------------------------------------------------------------------------
# STEP 1 — College roster
# ---------------------------------------------------------------------------

def _fetch_team_context(team_id, season, creds):
    """
    Return (college_name, team_token) from TeamNav.

    team_token is only returned when its embedded teamId matches the team we
    asked for — a token for a different team would make GetAthletes quietly
    return the wrong school's roster.
    """
    try:
        nav = _api_get(
            "/api/v1/TeamNav/Team",
            {"team": team_id, "sport": "xc", "season": season},
            creds,
        )
    except Exception:
        return None, None

    team = nav.get("team") or {}
    name = (team.get("Name") or team.get("TeamName") or "").strip() or None

    token = None
    for candidate in _collect_jwts(nav):
        if str(_jwt_team_id(candidate)) == str(team_id):
            token = candidate
            break

    return name, token


def _roster_via_season_best(team_id, gender, season, creds):
    """
    Roster from GetSeasonBest — the API behind the very
    /cross-country/{season}/season-bests page the old Selenium scraper read,
    and it takes a plain teamId. Returns (team_name, athletes, raw_count).
    """
    data = _api_get(
        "/api/v1/TeamHome/GetSeasonBest",
        {"teamId": team_id, "seasonId": season},
        creds,
    )
    records = _find_season_best_list(data)

    athletes, seen = [], set()
    for rec in records:
        athlete_id = rec.get("IDAthlete")
        if not athlete_id or athlete_id in seen:
            continue
        if rec.get("GenderID") != gender:
            continue
        name = f"{rec.get('FirstName', '')} {rec.get('LastName', '')}".strip()
        if not name:
            continue
        seen.add(athlete_id)
        athletes.append((athlete_id, name))

    return _team_name_from(data), athletes, len(records)


def _roster_via_get_athletes(team_id, gender, season, creds, team_token):
    """
    Roster from GetAthletes. This endpoint resolves the team from a team-scoped
    'anettokens' JWT rather than the query string, so it only works when that
    token could be found. Returns (team_name, athletes, raw_count).
    """
    extra = {"anettokens": team_token} if team_token else None
    data = _api_get(
        "/api/v1/TeamHome/GetAthletes",
        {"teamId": team_id, "seasonId": season},
        creds,
        extra_headers=extra,
    )
    entries = _find_athlete_list(data)

    athletes, seen = [], set()
    for entry in entries:
        athlete_id = entry.get("ID")
        name = (entry.get("Name") or "").strip()
        if not athlete_id or not name or athlete_id in seen:
            continue
        if entry.get("Gender") != gender:
            continue
        seen.add(athlete_id)
        athletes.append((athlete_id, name))

    return _team_name_from(data), athletes, len(entries)


def fetch_college_roster(team_id, gender, season, creds):
    """
    Return (college_name, athletes, note) for one college.

    GetSeasonBest is tried first because it accepts a plain teamId and is
    already proven against this API elsewhere in the project. GetAthletes is
    the fallback, since it needs a team-scoped token we may not be able to get.

    `note` describes what actually came back, so an empty roster reports why
    instead of just vanishing.
    """
    notes = []

    # TeamNav is the authoritative source for the display name ("UC San Diego"
    # rather than "Team 21488"), and it also carries the team-scoped token the
    # GetAthletes fallback needs — so one call covers both.
    college_name, team_token = _fetch_team_context(team_id, season, creds)

    try:
        nav_name, athletes, raw_count = _roster_via_season_best(
            team_id, gender, season, creds
        )
        college_name = college_name or nav_name
        if athletes:
            return (college_name or f"Team {team_id}"), athletes, \
                   f"GetSeasonBest: {len(athletes)} athlete(s)"
        notes.append(f"GetSeasonBest: {raw_count} record(s) returned, 0 matched gender={gender}")
    except Exception as e:
        notes.append(f"GetSeasonBest failed: {e}")

    try:
        nav_name, athletes, raw_count = _roster_via_get_athletes(
            team_id, gender, season, creds, team_token
        )
        college_name = college_name or nav_name
        if athletes:
            return (college_name or f"Team {team_id}"), athletes, \
                   f"GetAthletes: {len(athletes)} athlete(s)"
        notes.append(f"GetAthletes: {raw_count} record(s) returned, 0 matched gender={gender}")
    except Exception as e:
        notes.append(f"GetAthletes failed: {e}")

    return (college_name or f"Team {team_id}"), [], "; ".join(notes)


# ---------------------------------------------------------------------------
# STEP 2 — One athlete's high-school personal bests
# ---------------------------------------------------------------------------

def _best_personal_best(records, matches, sort_key, lower_is_better=True):
    """
    Return the best PB-flagged record matching `matches`, or None.

    PersonalBest is a bool on the XC bio and an int on the track bio (0 meaning
    "not a PB"), so a plain truthiness test covers both. Where several records
    carry the flag we keep the genuinely best mark.
    """
    best_rec = None
    best_val = None
    for rec in records:
        if not rec.get("PersonalBest"):
            continue
        if not matches(rec):
            continue
        val = rec.get(sort_key)
        if val is None:
            continue
        if best_val is None or (val < best_val if lower_is_better else val > best_val):
            best_rec, best_val = rec, val
    return best_rec


def _school_from_records(records):
    """
    Return (school_id, season) for the athlete's most recent high school.

    Every record here is already level=4, so any SchoolID present belongs to a
    high school; the newest season wins if they transferred.
    """
    best_sid, best_season = None, None
    for rec in records:
        sid = rec.get("SchoolID")
        if not isinstance(sid, int):
            continue
        season = rec.get("SeasonID") or 0
        if best_season is None or season > best_season:
            best_sid, best_season = sid, season
    return best_sid, best_season


def _lookup_school_name(school_id, sport, season, creds, cache):
    """Resolve a SchoolID to its name, cached for the whole run."""
    if school_id in cache:
        return cache[school_id]
    name = ""
    try:
        nav = _api_get(
            "/api/v1/TeamNav/Team",
            {"team": school_id, "sport": sport, "season": season or COLLEGE_XC_SEASON},
            creds,
        )
        team = nav.get("team") or {}
        name = (team.get("Name") or team.get("TeamName") or "").strip()
    except Exception:
        name = ""
    cache[school_id] = name
    return name


def _fetch_bio(athlete_id, sport, creds):
    """
    Return the athlete's high-school result records for one sport.

    Returns None if the request itself failed, so a network error stays
    distinguishable from an athlete who genuinely has no HS results.
    """
    try:
        data = _api_get(
            "/api/v1/AthleteBio/GetAthleteBioData",
            {"athleteId": athlete_id, "sport": sport, "level": _HS_LEVEL},
            creds,
        )
    except Exception:
        return None
    return _find_results_list(data)


def fetch_athlete_hs_prs(athlete_id, tf_events, xc_events, creds, school_cache):
    """
    Return (hs_school, marks).

    marks[event] is a mark string, or None when the athlete has no high-school
    data for that sport at all. An absent key means they have HS data but no
    mark for that particular event — matching the old CSV's ""/"N/A" split.
    """
    marks = {}
    school_id = school_season = None
    school_sport = "tf"

    # ── Track & Field ────────────────────────────────────────────────────
    if tf_events:
        records = _fetch_bio(athlete_id, "tf", creds)
        if records is not None:
            if not records:
                for ev in tf_events:
                    marks[ev] = None
            else:
                school_id, school_season = _school_from_records(records)
                for ev in tf_events:
                    event_id = TF_EVENT_IDS.get(ev)
                    if event_id is None:
                        continue  # unmapped event — reported by the caller
                    rec = _best_personal_best(
                        records,
                        lambda r, eid=event_id: r.get("EventID") == eid,
                        "SortInt",
                        lower_is_better=not is_field_event(ev),
                    )
                    if rec:
                        marks[ev] = _format_mark(rec.get("Result", ""), ev)

    # ── Cross Country ────────────────────────────────────────────────────
    if xc_events:
        records = _fetch_bio(athlete_id, "xc", creds)
        if records is not None:
            if not records:
                for ev in xc_events:
                    marks[ev] = None
            else:
                if school_id is None:
                    school_id, school_season = _school_from_records(records)
                    school_sport = "xc"
                for ev in xc_events:
                    distance = XC_EVENT_DISTANCES.get(ev)
                    if distance is None:
                        continue
                    rec = _best_personal_best(
                        records,
                        lambda r, d=distance: r.get("Distance") == d,
                        "SortValue",
                    )
                    if rec:
                        marks[ev] = _format_mark(rec.get("Result", ""), ev)

    hs_school = ""
    if school_id is not None:
        hs_school = _lookup_school_name(
            school_id, school_sport, school_season, creds, school_cache
        )

    return hs_school, marks


def _season_hint(team_id, gender, season, creds):
    """
    When the configured season comes back empty, check the neighbouring seasons
    so the error can name the one that actually has data. Purely diagnostic —
    it never changes which season gets scraped.
    """
    for candidate in (season + 1, season - 1):
        try:
            _, athletes, _ = _roster_via_season_best(team_id, gender, candidate, creds)
        except Exception:
            continue
        if athletes:
            return (f" Season {candidate} does have {len(athletes)} athlete(s) for team "
                    f"{team_id} — set xc_season = {candidate} in config.py.")
    return ""


# ---------------------------------------------------------------------------
# MAIN ENTRY POINT
# ---------------------------------------------------------------------------

def run_college_scrape(team_ids, gender, selected_events, status_callback=None):
    """
    Scrape one or more college team IDs in sequence, combining every athlete
    into a single CSV.

    team_ids: list of str
    status_callback(message: str, progress: int 0-100)

    Returns (csv_string, error_message) — one of the two is always None.
    """

    def cb(msg, pct=None):
        if status_callback:
            status_callback(msg, pct)

    # Split the selection into the two bios that have to be fetched
    selected_tf = [e for e in selected_events if e not in XC_EVENTS]
    selected_xc = [e for e in selected_events if e in XC_EVENTS]

    # Preserve column order: TF first, then XC
    event_columns = selected_tf + selected_xc

    unmapped = [e for e in selected_tf if TF_EVENT_IDS.get(e) is None]
    if unmapped:
        cb(f"Note: no EventID known yet for {', '.join(unmapped)} — "
           f"those columns will be left blank.")

    if not [e for e in selected_tf if TF_EVENT_IDS.get(e) is not None] and not selected_xc:
        return None, (
            "None of the selected events can be scraped yet. Supported events: "
            + ", ".join([e for e, i in TF_EVENT_IDS.items() if i is not None]
                        + list(XC_EVENT_DISTANCES))
        )

    try:
        creds = load_creds()
        refresh_token_if_needed(creds)
    except Exception as e:
        return None, f"Athletic.net credentials problem: {e}"

    all_results = []   # (athlete_id, name, college_name, hs_school, marks)
    roster_notes = []  # why a team came back empty, surfaced in the final error
    school_cache = {}
    n_teams = len(team_ids)

    try:
        for t_idx, team_id in enumerate(team_ids):
            # Each team gets an equal slice of 0–95 % progress
            t_start = int((t_idx / n_teams) * 95)
            t_end   = int(((t_idx + 1) / n_teams) * 95)

            def team_cb(msg, pct=None, _s=t_start, _e=t_end):
                if pct is None:
                    cb(msg)
                else:
                    cb(msg, _s + int((pct / 100) * (_e - _s)))

            # ── 1. Roster ─────────────────────────────────────────────────
            team_cb(f"[{t_idx+1}/{n_teams}] Fetching roster for team {team_id}...", 2)
            try:
                college_name, athletes, note = fetch_college_roster(
                    team_id, gender, COLLEGE_XC_SEASON, creds
                )
            except Exception as e:
                note = f"unexpected error: {e}"
                college_name, athletes = f"Team {team_id}", []

            if not athletes:
                detail = f"team {team_id}, season {COLLEGE_XC_SEASON}, gender {gender} — {note}"
                roster_notes.append(detail)
                team_cb(f"[{t_idx+1}/{n_teams}] No athletes for {detail}", 100)
                continue

            team_cb(
                f"[{t_idx+1}/{n_teams}] {college_name}: {len(athletes)} athlete(s). "
                f"Fetching HS PRs...", 8
            )

            # ── 2. Each athlete's HS bests ────────────────────────────────
            n = len(athletes)
            for i, (athlete_id, name) in enumerate(athletes):
                if i % 5 == 0:
                    team_cb(
                        f"[{t_idx+1}/{n_teams}] {college_name} — {i+1}/{n}: {name}...",
                        8 + int((i / n) * 87),
                    )

                hs_school, marks = fetch_athlete_hs_prs(
                    athlete_id, selected_tf, selected_xc, creds, school_cache
                )
                all_results.append((athlete_id, name, college_name, hs_school, marks))
                time.sleep(random.uniform(0.25, 0.6))

        if not all_results:
            detail = " | ".join(roster_notes) if roster_notes else "no diagnostics captured"
            hint = _season_hint(team_ids[0], gender, COLLEGE_XC_SEASON, creds) if team_ids else ""
            return None, f"No athletes found. {detail}.{hint}"

        # ── 3. Build combined CSV ─────────────────────────────────────────
        cb("Building CSV...", 97)

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["Athlete Name", "College", "High School"] + event_columns)

        for athlete_id, name, college_name, hs_school, marks in all_results:
            safe_name = name.replace('"', "'")
            athlete_url = f"https://www.athletic.net/athlete/{athlete_id}/cross-country"
            row = [f'=HYPERLINK("{athlete_url}", "{safe_name}")', college_name, hs_school]
            for ev in event_columns:
                if ev in marks:
                    row.append("N/A" if marks[ev] is None else marks[ev])
                else:
                    row.append("")
            writer.writerow(row)

        cb("Done!", 100)
        return output.getvalue(), None

    except Exception as e:
        return None, str(e)
