"""
Scraper for athletic.net team event records via their internal API.
No browser required. Uses session credentials (JWT token + cookies)
obtained from your browser's DevTools Network tab.

Credentials are stored in anet_creds.json in the project directory.
"""

import os
import re
import json
import uuid
import time
import random
import base64
from pathlib import Path
from curl_cffi import requests
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.common.exceptions import WebDriverException
from webdriver_manager.chrome import ChromeDriverManager
from bs4 import BeautifulSoup

from database import (
    get_db, RELAY_EVENTS,
    is_field_event
)

from config import track_season as SEASON_YEAR
CREDS_FILE = Path(__file__).parent / "anet_creds.json"

# Map athletic.net API event names → internal DB event names (must match database.py EVENTS_*)
_API_EVENT_MAP = {
    "100 Meters":             "100m",
    "200 Meters":             "200m",
    "400 Meters":             "400m",
    "800 Meters":             "800m",
    "1600 Meters":            "1600m",
    "1 Mile":                 "1600m",
    "3200 Meters":            "3200m",
    "2 Mile":                 "3200m",
    "110m Hurdles":           "110m Hurdles",
    "110 Meter Hurdles":      "110m Hurdles",
    "110 Meters Hurdles":     "110m Hurdles",
    "100m Hurdles":           "100m Hurdles",
    "100 Meter Hurdles":      "100m Hurdles",
    "100 Meters Hurdles":     "100m Hurdles",
    "300m Hurdles":           "300m Hurdles",
    "300 Meter Hurdles":      "300m Hurdles",
    "300 Meters Hurdles":     "300m Hurdles",
    "4x100 Relay":            "4x100m Relay",
    "4 x 100 Meter Relay":    "4x100m Relay",
    "4x100 Meter Relay":      "4x100m Relay",
    "4x400 Relay":            "4x400m Relay",
    "4 x 400 Meter Relay":    "4x400m Relay",
    "4x400 Meter Relay":      "4x400m Relay",
    "Shot Put":               "Shot Put",
    "Discus":                 "Discus",
    "Long Jump":              "Long Jump",
    "Triple Jump":            "Triple Jump",
    "High Jump":              "High Jump",
}


# ---------------------------
# CREDENTIAL MANAGEMENT
# ---------------------------

def load_creds():
    """Load credentials from anet_creds.json. Raises if missing or invalid."""
    if not CREDS_FILE.exists():
        raise FileNotFoundError(
            "No athletic.net credentials found. Run: python setup_creds.py"
        )
    with open(CREDS_FILE) as f:
        data = json.load(f)
    if not data.get("token") or not data.get("cookies"):
        raise ValueError("anet_creds.json is missing 'token' or 'cookies'.")
    return data


def save_creds(token, cookies):
    """Save credentials to anet_creds.json."""
    with open(CREDS_FILE, "w") as f:
        json.dump({"token": token.strip(), "cookies": cookies.strip()}, f, indent=2)


def get_creds_status():
    """Return dict describing whether credentials are configured and if they're expired."""
    if not CREDS_FILE.exists():
        return {"configured": False}
    try:
        creds = load_creds()
        payload_b64 = creds["token"].split(".")[1]
        payload_b64 += "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.b64decode(payload_b64))
        exp = payload.get("exp")
        expired = exp is not None and time.time() > exp
        from datetime import datetime, timezone
        exp_str = datetime.fromtimestamp(exp, tz=timezone.utc).isoformat() if exp else None
        return {"configured": True, "expires": exp_str, "expired": expired}
    except Exception as e:
        return {"configured": False, "error": str(e)}


_TOKEN_ENDPOINTS = [
    "/api/v1/Auth/GetUserSiteRolesToken",
    "/api/v1/User/GetSiteRolesToken",
    "/api/v1/auth/site-roles-token",
]


def _fetch_fresh_token(cookie_str):
    """Try known endpoints to get a fresh JWT using stored cookies. Returns token or None."""
    headers = {
        "accept": "application/json, text/plain, */*",
        "accept-language": "en-US,en;q=0.9",
        "anet-appinfo": "web:web:0:420",
        "pageguid": str(uuid.uuid4()),
        "referer": "https://www.athletic.net/",
        "user-agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/147.0.0.0 Safari/537.36"
        ),
    }
    for path in _TOKEN_ENDPOINTS:
        try:
            resp = requests.get(
                f"https://www.athletic.net{path}",
                headers=headers,
                cookies=_parse_cookie_str(cookie_str),
                impersonate="chrome146",
                timeout=10,
            )
            if resp.status_code == 200:
                data = resp.json()
                token = data.get("token") or data.get("Token") or data.get("jwt")
                if token:
                    return token
        except Exception:
            pass
    return None


def refresh_token_if_needed(creds):
    """
    If the JWT in creds is expired, fetch a fresh one using stored cookies.
    Updates creds in-place and saves to disk. Raises RuntimeError if refresh fails.
    """
    try:
        payload_b64 = creds["token"].split(".")[1]
        payload_b64 += "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.b64decode(payload_b64))
        exp = payload.get("exp")
    except Exception:
        exp = None

    if exp is None or time.time() <= exp:
        return  # Token still valid

    print("Token expired — refreshing automatically...")
    new_token = _fetch_fresh_token(creds["cookies"])
    if not new_token:
        raise RuntimeError(
            "Token is expired and auto-refresh failed. "
            "Your browser cookies may have expired. Run: python setup_creds.py"
        )
    creds["token"] = new_token
    save_creds(new_token, creds["cookies"])
    print("Token refreshed successfully.")


# ---------------------------
# SELENIUM UTILITIES (used by meet_scraper and college_scraper)
# ---------------------------

# webdriver_manager installs chromedriver, but never the browser itself. If the
# browser is missing or installed somewhere unusual, Selenium fails with the
# unhelpful "cannot find Chrome binary", so we look in the usual places first.
_BROWSER_CANDIDATES = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
    r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
    r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe",
)

_NO_BROWSER_HELP = (
    "Could not find Chrome, which the Meet Scraper and College Scraper both need. "
    "Either install Google Chrome (https://www.google.com/chrome/), or set the "
    "CHROME_BINARY environment variable to the full path of an existing "
    "chrome.exe or brave.exe."
)


def find_browser_binary():
    """
    Return a path to a Chromium-based browser, or None to let Selenium fall back
    to its own auto-detection. Set CHROME_BINARY to override.
    """
    override = os.environ.get("CHROME_BINARY", "").strip().strip('"')
    if override:
        if Path(override).exists():
            return override
        print(f"Warning: CHROME_BINARY points at '{override}', which does not exist — ignoring.")

    for candidate in _BROWSER_CANDIDATES:
        path = os.path.expandvars(candidate)
        if "%" in path:
            continue  # env var wasn't set, so the path never resolved
        if Path(path).exists():
            return path
    return None


def make_driver():
    opts = Options()
    opts.add_argument("--headless=new")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--log-level=3")
    opts.add_argument("--window-size=1920,1080")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36")

    binary = find_browser_binary()
    if binary:
        opts.binary_location = binary

    try:
        driver = webdriver.Chrome(
            service=Service(ChromeDriverManager().install()),
            options=opts,
        )
    except WebDriverException as e:
        if "cannot find chrome binary" in str(e).lower():
            raise RuntimeError(_NO_BROWSER_HELP) from e
        raise
    driver.execute_cdp_cmd("Network.enable", {})
    driver.execute_cdp_cmd("Network.setBlockedURLs", {"urls": [
        "*.png", "*.jpg", "*.gif", "*.svg", "*.woff", "*.woff2",
        "*.ttf", "*.css", "*.ico", "googletagmanager.com/*",
        "google-analytics.com/*", "doubleclick.net/*",
    ]})
    return driver


def extract_mark_text(td):
    """Extract raw mark text from a result <td>, ignoring child spans."""
    a = td.find("a")
    if a:
        text_parts = [t for t in a.strings]
        if text_parts:
            return text_parts[0].strip()
    return td.get_text(strip=True)


# ---------------------------
# API HELPERS
# ---------------------------

def _parse_cookie_str(cookie_str):
    """Parse a browser cookie string into a dict for requests."""
    cookies = {}
    for part in cookie_str.split(";"):
        part = part.strip()
        if "=" in part:
            k, v = part.split("=", 1)
            cookies[k.strip()] = v.strip()
    return cookies


def _api_get(path, params, creds, extra_headers=None):
    """
    Authenticated GET to the athletic.net API. Returns parsed JSON.

    extra_headers is merged in last — used to pass endpoint-specific headers
    such as the team-scoped 'anettokens' JWT that TeamHome endpoints want.
    """
    headers = {
        "accept": "application/json, text/plain, */*",
        "accept-language": "en-US,en;q=0.9",
        "anet-appinfo": "web:web:0:420",
        "anet-site-roles-token": creds["token"],
        "pageguid": str(uuid.uuid4()),
        "priority": "u=1, i",
        "referer": f"https://www.athletic.net{path.replace('/api/v1', '')}",
        "user-agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/147.0.0.0 Safari/537.36"
        ),
        "sec-ch-ua": '"Brave";v="147", "Not.A/Brand";v="8", "Chromium";v="147"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-origin",
        "sec-gpc": "1",
    }
    if extra_headers:
        headers.update(extra_headers)
    resp = requests.get(
        f"https://www.athletic.net{path}",
        params=params,
        headers=headers,
        cookies=_parse_cookie_str(creds["cookies"]),
        impersonate="chrome146",
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()


# ---------------------------
# VALUE PARSING
# ---------------------------

def parse_time_to_seconds(raw):
    """Convert a time string like '4:26.12' or '11.11' to float seconds."""
    s = raw.strip().rstrip("h").strip()
    s = re.sub(r'\s*\(.*?\)', '', s).strip()
    if not s:
        return None
    try:
        parts = s.split(":")
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        elif len(parts) == 1:
            return float(parts[0])
    except (ValueError, IndexError):
        return None
    return None


def parse_distance_to_inches(raw):
    """Convert a field mark like "44' 7\"" to float inches."""
    s = raw.strip()
    s = re.sub(r'\s*\(.*?\)', '', s).strip()
    m = re.match(r"(\d+)'\s*([\d.]+)\"?", s)
    if m:
        return int(m.group(1)) * 12.0 + float(m.group(2))
    m2 = re.match(r"(\d+)'$", s)
    if m2:
        return int(m2.group(1)) * 12.0
    return None


def _clean_result(result_str):
    """Strip timing-suffix letters (a=auto, h=hand) but preserve ' and " for field marks."""
    return re.sub(r"[a-zA-Z]+$", "", result_str.strip()).strip()


def _dash_to_feet_inches(raw):
    """If raw is in dash format (e.g. '46-01.00'), return formatted feet/inches string.
    Returns None if raw is not in that format."""
    s = raw.strip()
    m = re.match(r'^(\d+)-(\d+(?:\.\d+)?)$', s)
    if not m:
        return None
    total_inches = int(m.group(1)) * 12 + round(float(m.group(2)))
    feet = total_inches // 12
    rem = total_inches % 12
    return f"{feet}' {rem}\""


def _meters_to_feet_inches(raw):
    """If raw is a metric field mark (e.g. '1.78m'), return formatted feet/inches string.
    Returns None if raw is not a metric value."""
    s = raw.strip()
    if not re.match(r'^[\d.]+m$', s, re.IGNORECASE):
        return None
    try:
        meters = float(s[:-1])
        total_inches = round(meters * 39.3701)
        feet = total_inches // 12
        rem = total_inches % 12
        return f"{feet}' {rem}\""
    except ValueError:
        return None


def _parse_field_inches(pr_time, sort_int):
    """Parse a field event result to inches, trying imperial then metric then SortInt."""
    val = parse_distance_to_inches(pr_time)
    if val is not None:
        return val
    # Metric format (e.g., "13.58" after stripping 'm')
    try:
        meters = float(pr_time.strip())
        return meters * 39.3701
    except ValueError:
        pass
    # Last resort: SortInt is in centimeters
    return sort_int / 2.54 if sort_int is not None else None


# ---------------------------
# API RESPONSE PARSING
# ---------------------------

# Only accept results thrown/put with varsity-weight implements.
# Frosh/soph events use lighter weights and appear with a different Description.
_VARSITY_IMPLEMENT = {
    ("M", "Shot Put"): "12lb",
    ("M", "Discus"):   "1.6kg",
    ("F", "Shot Put"): "4kg",
    ("F", "Discus"):   "1kg",
}


def _parse_api_records(records, genders_wanted):
    """
    Convert the API eventRecords list into:
    { gender: { event_name: [(athlete_name, grade, pr_time, pr_seconds), ...] } }
    """
    out = {g: {} for g in genders_wanted}
    unrecognized = {}  # api_event_name -> set of genders that saw it

    for rec in records:
        gender = rec.get("Gender")
        if gender not in genders_wanted:
            continue

        api_event = rec.get("Event") or ""
        event_name = _API_EVENT_MAP.get(api_event)
        if not event_name:
            unrecognized.setdefault(repr(api_event), set()).add(gender)
            continue

        required_desc = _VARSITY_IMPLEMENT.get((gender, event_name))
        if required_desc is not None:
            if (rec.get("Description") or "").strip() != required_desc:
                continue

        limit = 1 if event_name in RELAY_EVENTS else 10
        bucket = out[gender].setdefault(event_name, [])
        if len(bucket) >= limit:
            continue

        raw_result = rec.get("Result", "")
        sort_int = rec.get("SortInt")

        if is_field_event(event_name):
            pr_time = _meters_to_feet_inches(raw_result) or _dash_to_feet_inches(raw_result) or _clean_result(raw_result)
            pr_seconds = _parse_field_inches(pr_time, sort_int)
        else:
            pr_time = _clean_result(raw_result)
            pr_seconds = sort_int / 1000 if sort_int is not None else parse_time_to_seconds(pr_time)

        if event_name in RELAY_EVENTS:
            athlete_name = "Relay Team"
            grade = ""
        else:
            first = rec.get("FirstName", "")
            last = rec.get("LastName", "")
            athlete_name = f"{first} {last}".strip()
            grade = str(rec.get("GradeID", ""))

        if athlete_name and pr_time:
            ath_net_id = None if event_name in RELAY_EVENTS else rec.get("IDAthlete")
            bucket.append((athlete_name, grade, pr_time, pr_seconds, ath_net_id))

    for g in genders_wanted:
        summary = ", ".join(f"{e}={len(a)}" for e, a in sorted(out[g].items()))
        print(f"  [{g}] parsed: {summary or '(none)'}")
    if unrecognized:
        print(f"  UNRECOGNIZED API event names: {dict(unrecognized)}")

    return out


# ---------------------------
# EVENT ORDER REMAPPING
# ---------------------------

def _remap_event_orders(team_id, gender, old_id_to_key, key_to_new_id, conn, event_name=None):
    """
    After athlete_prs rows are replaced for team_id/gender, update saved dual-meet
    event orders so stored athlete IDs stay valid.

    old_id_to_key : {old_id: (athlete_name, event_name)}
    key_to_new_id : {(athlete_name, event_name): new_id}
    event_name    : if given, only update orders for that specific event

    IDs from other teams are preserved. Athletes no longer in fresh data are dropped.
    """
    old_ids = set(old_id_to_key.keys())

    league_row = conn.execute(
        "SELECT league_id FROM teams WHERE id = ?", (team_id,)
    ).fetchone()
    if not league_row:
        return
    league_id = league_row["league_id"]

    def remap(ids_list):
        result = []
        for aid in ids_list:
            if aid in old_ids:
                key = old_id_to_key.get(aid)
                new_id = key_to_new_id.get(key) if key else None
                if new_id is not None:
                    result.append(new_id)
            else:
                result.append(aid)
        return result

    for meet_row in conn.execute(
        "SELECT id FROM dual_meets WHERE league_id = ? AND (team1_id = ? OR team2_id = ?)",
        (league_id, team_id, team_id)
    ).fetchall():
        q = ("SELECT id, athlete_ids_json FROM dual_meet_event_orders "
             "WHERE meet_id = ? AND gender = ?")
        p = [meet_row["id"], gender]
        if event_name:
            q += " AND event_name = ?"
            p.append(event_name)
        for row in conn.execute(q, p).fetchall():
            new_list = remap(json.loads(row["athlete_ids_json"]))
            conn.execute(
                "UPDATE dual_meet_event_orders SET athlete_ids_json = ? WHERE id = ?",
                (json.dumps(new_list), row["id"])
            )


# ---------------------------
# MAIN SCRAPE FUNCTIONS
# ---------------------------

def scrape_team(team_id, athletic_net_id, gender_code, status_callback=None):
    """
    Fetch event records for a team from the athletic.net API and save to DB.
    gender_code: "M", "F", or "B" (both)
    """
    def log(msg):
        if status_callback:
            status_callback(msg)
        print(msg)

    log(f"Fetching event records for team {athletic_net_id}...")
    creds = load_creds()
    refresh_token_if_needed(creds)

    data = _api_get(
        "/api/v1/TeamHome/GetTeamEventRecords",
        {"teamId": athletic_net_id, "seasonId": SEASON_YEAR},
        creds,
    )
    records = data.get("eventRecords", [])
    log(f"  Got {len(records)} records from API")

    genders_to_save = ["M", "F"] if gender_code == "B" else [gender_code]
    parsed = _parse_api_records(records, genders_to_save)

    team_name = data.get("teamName") or data.get("TeamName")
    logo_url = None
    try:
        nav = _api_get(
            "/api/v1/TeamNav/Team",
            {"team": athletic_net_id, "sport": "tf", "season": SEASON_YEAR},
            creds,
        )
        raw_url = (nav.get("team") or {}).get("MascotUrl") or ""
        if raw_url:
            logo_url = ("https:" + raw_url) if raw_url.startswith("//") else raw_url
    except Exception:
        pass

    conn = get_db()
    if team_name:
        conn.execute("UPDATE teams SET name = ? WHERE id = ?", (team_name, team_id))
    if logo_url:
        conn.execute("UPDATE teams SET logo_url = ? WHERE id = ?", (logo_url, team_id))
    conn.commit()
    conn.close()
    if team_name:
        log(f"  Team name: {team_name}")

    total_inserted = 0

    for g in genders_to_save:
        events_data = parsed.get(g, {})
        conn = get_db()
        try:
            old_rows = conn.execute(
                "SELECT id, athlete_name, event_name FROM athlete_prs "
                "WHERE team_id = ? AND gender = ?",
                (team_id, g)
            ).fetchall()
            old_id_to_key = {r["id"]: (r["athlete_name"], r["event_name"]) for r in old_rows}

            conn.execute(
                "DELETE FROM athlete_prs WHERE team_id = ? AND gender = ?",
                (team_id, g)
            )
            inserted = 0
            for event_display, athletes in events_data.items():
                for (name, grade, mark_str, sort_val, ath_net_id) in athletes:
                    conn.execute(
                        """INSERT INTO athlete_prs
                           (team_id, event_name, gender, athlete_name, grade, pr_time, pr_seconds, athletic_net_id)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (team_id, event_display, g, name, grade, mark_str, sort_val, ath_net_id)
                    )
                    inserted += 1
            conn.commit()

            new_rows = conn.execute(
                "SELECT id, athlete_name, event_name FROM athlete_prs "
                "WHERE team_id = ? AND gender = ?",
                (team_id, g)
            ).fetchall()
            key_to_new_id = {(r["athlete_name"], r["event_name"]): r["id"] for r in new_rows}
            _remap_event_orders(team_id, g, old_id_to_key, key_to_new_id, conn)
            conn.commit()

            log(f"  Saved {inserted} records for gender={g}")
            total_inserted += inserted
        finally:
            conn.close()

    return total_inserted


def scrape_event_for_teams(team_ids, athletic_net_ids, event_name, gender_code, status_callback=None):
    """Re-fetch event records for each team and update only the specified event in the DB."""
    def log(msg):
        if status_callback:
            status_callback(msg)
        print(msg)

    creds = load_creds()
    refresh_token_if_needed(creds)
    genders = ["M", "F"] if gender_code == "B" else [gender_code]

    for team_id, athletic_net_id in zip(team_ids, athletic_net_ids):
        log(f"  Syncing {event_name} ({gender_code}) for team {athletic_net_id}")

        try:
            data = _api_get(
                "/api/v1/TeamHome/GetTeamEventRecords",
                {"teamId": athletic_net_id, "seasonId": SEASON_YEAR},
                creds,
            )
        except Exception as e:
            log(f"    API error for {athletic_net_id}: {e}")
            continue

        records = data.get("eventRecords", [])
        parsed = _parse_api_records(records, genders)

        team_name = data.get("teamName") or data.get("TeamName")
        if team_name:
            conn = get_db()
            conn.execute("UPDATE teams SET name = ? WHERE id = ?", (team_name, team_id))
            conn.commit()
            conn.close()

        for g in genders:
            athletes = parsed.get(g, {}).get(event_name, [])
            conn = get_db()
            try:
                old_rows = conn.execute(
                    "SELECT id, athlete_name FROM athlete_prs "
                    "WHERE team_id = ? AND gender = ? AND event_name = ?",
                    (team_id, g, event_name)
                ).fetchall()
                old_id_to_key = {r["id"]: (r["athlete_name"], event_name) for r in old_rows}

                conn.execute(
                    "DELETE FROM athlete_prs WHERE team_id = ? AND gender = ? AND event_name = ?",
                    (team_id, g, event_name)
                )
                for (name, grade, mark_str, sort_val, ath_net_id) in athletes:
                    conn.execute(
                        """INSERT INTO athlete_prs
                           (team_id, event_name, gender, athlete_name, grade, pr_time, pr_seconds, athletic_net_id)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (team_id, event_name, g, name, grade, mark_str, sort_val, ath_net_id)
                    )
                conn.commit()

                new_rows = conn.execute(
                    "SELECT id, athlete_name FROM athlete_prs "
                    "WHERE team_id = ? AND gender = ? AND event_name = ?",
                    (team_id, g, event_name)
                ).fetchall()
                key_to_new_id = {(r["athlete_name"], event_name): r["id"] for r in new_rows}
                _remap_event_orders(team_id, g, old_id_to_key, key_to_new_id, conn,
                                    event_name=event_name)
                conn.commit()
            finally:
                conn.close()

        time.sleep(random.uniform(0.3, 0.8))
