"""
Meet Scraper for athletic.net
Given a meet ID, scrapes all teams entered in that meet, then pulls
each athlete's season-best (or lifetime PR for non-PB entries) for
the selected events. Returns a CSV string ready for download.
"""

import re
import io
import csv
import time
import random

from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from bs4 import BeautifulSoup

from database import RELAY_EVENTS, event_header_matches, is_field_event
from scraper import (
    make_driver,
    parse_time_to_seconds,
    parse_distance_to_inches,
    extract_mark_text,
)

from config import track_season as SEASON_YEAR

# All events available to the meet scraper (superset of boys + girls league events)
ALL_EVENTS = [
    "100m",
    "200m",
    "400m",
    "800m",
    "1600m",
    "3200m",
    "110m Hurdles",
    "100m Hurdles",
    "300m Hurdles",
    "4x100m Relay",
    "4x400m Relay",
    "Shot Put",
    "Discus",
    "High Jump",
    "Long Jump",
    "Triple Jump",
]

# Maps our display names → prefixes used in the athlete's individual track page histEvent tables
ATHLETE_PAGE_EVENT_PREFIXES = {
    "100m":          ["100 Meters"],
    "200m":          ["200 Meters"],
    "400m":          ["400 Meters"],
    "800m":          ["800 Meters"],
    "1600m":         ["1600 Meters"],
    "3200m":         ["3200 Meters"],
    "110m Hurdles":  ["110m Hurdles", "110 Meter Hurdles"],
    "100m Hurdles":  ["100m Hurdles", "100 Meter Hurdles"],
    "300m Hurdles":  ["300m Hurdles", "300 Meter Hurdles"],
    "Shot Put":      ["Shot Put"],
    "Discus":        ["Discus"],
    "High Jump":     ["High Jump"],
    "Long Jump":     ["Long Jump"],
    "Triple Jump":   ["Triple Jump"],
}


# ---------------------------------------------------------------------------
# STEP 1 — Scrape the meet teams page
# ---------------------------------------------------------------------------

def scrape_meet_teams(driver, meet_id, status_callback=None):
    """
    Hit https://www.athletic.net/TrackAndField/meet/{meet_id}/teams
    and return a list of (team_id_str, team_name) tuples.
    """
    url = f"https://www.athletic.net/TrackAndField/meet/{meet_id}/teams"
    if status_callback:
        status_callback("Loading meet page...", 2)

    driver.get(url)

    # Wait for Angular to populate at least one team link
    try:
        WebDriverWait(driver, 25).until(
            EC.presence_of_element_located(
                (By.CSS_SELECTOR, "a[href*='/team/'][href*='track-and-field']")
            )
        )
    except Exception:
        pass

    time.sleep(2)
    soup = BeautifulSoup(driver.page_source, "html.parser")

    teams = []
    seen = set()

    for a in soup.find_all("a", href=True):
        href = a.get("href", "")
        m = re.match(r"^/team/(\d+)/track-and-field-outdoor", href)
        if not m:
            continue
        team_id = m.group(1)
        if team_id in seen:
            continue
        seen.add(team_id)

        # Team name lives in a non-logo <div> inside the link.
        # The logo <div> has no text so the get_text() guard below is
        # usually enough, but we also check the class string.
        team_name = ""
        for div in a.find_all("div"):
            text = div.get_text(strip=True)
            cls  = " ".join(div.get("class", []))
            if text and "logo" not in cls:
                team_name = text
                break
        if not team_name:
            team_name = f"Team {team_id}"   # placeholder; overridden in step 2

        teams.append((team_id, team_name))

    return teams


# Prefixes that athletic.net may prepend to the team name on headers / titles
_STRIP_PREFIXES = (
    "event records:",
    "event records :",
    "event records -",
    "team event records:",
    "team event records -",
)

def _clean_team_name(text):
    """Strip any 'Event Records: ' prefix and excess whitespace."""
    cleaned = text.strip()
    lower   = cleaned.lower()
    for prefix in _STRIP_PREFIXES:
        if lower.startswith(prefix):
            cleaned = cleaned[len(prefix):].strip()
            break
    return cleaned


def _team_name_from_event_records_soup(soup, team_id):
    """
    Try to read the real team name from an already-parsed event-records page.
    Returns None if nothing reliable is found.

    Tries, in order:
      1. Page <title>  e.g. "Aliso Niguel - 2026 Outdoor Track & Field Event Records | Athletic.net"
      2. First h1 / h2 (athletic.net uses an h1 like "Event Records: Aliso Niguel")
      3. A <a> link whose href contains this team_id
    """
    # 1. Page title — take everything before the first " - " or " | "
    title_tag = soup.find("title")
    if title_tag:
        title_text = title_tag.get_text(strip=True)
        for sep in (" - ", " | "):
            if sep in title_text:
                candidate = _clean_team_name(title_text.split(sep)[0])
                if candidate and len(candidate) > 2:
                    return candidate

    # 2. First h1 / h2 — strip any "Event Records:" prefix
    for tag in ("h1", "h2"):
        el = soup.find(tag)
        if el:
            text = _clean_team_name(el.get_text(strip=True))
            if text and len(text) > 2:
                return text

    # 3. A link whose href contains this team_id
    for a in soup.find_all("a", href=True):
        if f"/team/{team_id}/" in a.get("href", ""):
            text = _clean_team_name(a.get_text(strip=True))
            if text and len(text) > 2:
                return text

    return None


# ---------------------------------------------------------------------------
# STEP 2 — Parse event-records page for selected events (no top-N cap)
# ---------------------------------------------------------------------------

def parse_team_events_for_meet(soup, gender, selected_events, team_name):
    """
    Parse the event-records BeautifulSoup page for the requested gender and
    selected events.  Returns a dict keyed by athlete_id:

    {
        athlete_id: {
            "name":   str,
            "team":   str,
            "gender": "Male"|"Female",
            "grade":  str,
            "events": { event_name: {"mark": str, "is_pb": bool} }
        }
    }

    Relay entries are keyed by f"relay_{team_name}_{event_name}" so each team
    gets one relay row per selected relay event.
    """
    athletes = {}

    # Only non-relay events that were selected
    selected_individual = [e for e in selected_events if e not in RELAY_EVENTS]
    selected_relay = [e for e in selected_events if e in RELAY_EVENTS]

    # Find the correct gender section (col-xl-6 div with Mens or Womens h3)
    for section in soup.find_all("div", class_=re.compile(r"col-xl-6")):
        h3 = section.find("h3")
        if not h3:
            continue
        h3_text = "".join(h3.find_all(string=True, recursive=False)).strip().lower()

        if gender == "M" and "men" in h3_text and "women" not in h3_text:
            pass
        elif gender == "F" and "women" in h3_text:
            pass
        else:
            continue

        table = section.find("table")
        if not table:
            continue
        tbody = table.find("tbody")
        if not tbody:
            continue

        rows = tbody.find_all("tr", recursive=False)
        current_event = None      # display name we're currently under
        seen_events_set = set()   # prevents double-counting Shot Put/Discus weight variants
        relay_done = set()        # relay events already captured for this team

        for row in rows:
            classes = row.get("class", [])

            # ── Event header ──────────────────────────────────────────────
            if "EventHeader" in classes:
                span = row.find("span", class_="sticky-cell")
                header_text = span.get_text(strip=True) if span else row.get_text(strip=True)

                matched = None
                for ev in selected_events:
                    if event_header_matches(header_text, ev):
                        # Skip second weight variant for Shot Put / Discus
                        if ev in seen_events_set and ev in ("Shot Put", "Discus"):
                            matched = None
                            break
                        matched = ev
                        break

                current_event = matched
                if matched:
                    seen_events_set.add(matched)
                continue

            if current_event is None:
                continue

            # ── Individual result row ─────────────────────────────────────
            if "resultIndividual" in classes and current_event in selected_individual:
                tds = row.find_all("td", recursive=False)
                if len(tds) < 6:
                    continue

                grade = tds[2].get_text(strip=True) if len(tds) > 2 else ""

                name_td = row.find("td", class_=re.compile(r"athlete-name"))
                if not name_td:
                    continue
                name_a = name_td.find("a")
                if not name_a:
                    continue
                athlete_name = name_a.get_text(strip=True)
                id_match = re.search(r"/athlete/(\d+)/", name_a.get("href", ""))
                if not id_match:
                    continue
                athlete_id = id_match.group(1)

                # Find the result <td> and extract mark + PB flag
                mark_str = None
                is_pb = False
                for i, td in enumerate(tds):
                    a_tag = td.find("a", href=re.compile(r"/result/"))
                    if a_tag:
                        mark_str = extract_mark_text(td)
                        # PB badge lives in the very next td
                        if i + 1 < len(tds):
                            pb_a = tds[i + 1].find("a", class_="small")
                            if pb_a and pb_a.get_text(strip=True) == "PB":
                                is_pb = True
                        break

                if not mark_str:
                    continue

                # Store the exact href so URL and name stay permanently paired.
                raw_href    = name_a.get("href", "").split("?")[0].rstrip("/")
                athlete_url = (
                    f"https://www.athletic.net{raw_href}"
                    if raw_href.startswith("/")
                    else f"https://www.athletic.net/athlete/{athlete_id}/track-and-field"
                )

                if athlete_id not in athletes:
                    athletes[athlete_id] = {
                        "name":   athlete_name,
                        "url":    athlete_url,
                        "team":   team_name,
                        "gender": "Male" if gender == "M" else "Female",
                        "grade":  grade,
                        "events": {},
                    }
                elif not athletes[athlete_id]["grade"] and grade:
                    athletes[athlete_id]["grade"] = grade

                athletes[athlete_id]["events"][current_event] = {
                    "mark":   mark_str,
                    "is_pb":  is_pb,
                }

            # ── Relay result row ──────────────────────────────────────────
            elif "resultRelay" in classes and current_event in selected_relay:
                if current_event in relay_done:
                    continue

                for td in row.find_all("td", recursive=False):
                    a_tag = td.find("a", href=re.compile(r"/result/"))
                    if not a_tag:
                        continue
                    mark_str = extract_mark_text(td)
                    if not mark_str or not re.match(r"[\d:.]+", mark_str):
                        break

                    # Check PB for relay
                    all_tds = row.find_all("td", recursive=False)
                    is_pb = False
                    for i2, td2 in enumerate(all_tds):
                        if td2 is td and i2 + 1 < len(all_tds):
                            pb_a = all_tds[i2 + 1].find("a", class_="small")
                            if pb_a and pb_a.get_text(strip=True) == "PB":
                                is_pb = True
                            break

                    relay_key = f"relay_{team_name}__{current_event}"
                    if relay_key not in athletes:
                        athletes[relay_key] = {
                            "name":   team_name,
                            "team":   team_name,
                            "gender": "Male" if gender == "M" else "Female",
                            "grade":  "",
                            "events": {},
                        }
                    athletes[relay_key]["events"][current_event] = {
                        "mark":  mark_str,
                        "is_pb": is_pb,
                    }
                    relay_done.add(current_event)
                    break

    return athletes


# ---------------------------------------------------------------------------
# STEP 3 — Fallback: scrape individual athlete page for lifetime PR
# ---------------------------------------------------------------------------

def scrape_athlete_lifetime_pr(driver, athlete_id, event_display_name):
    """
    Visit the athlete's track-and-field page and return their all-time best
    mark string for the given event, or None if unavailable.
    """
    if event_display_name in RELAY_EVENTS:
        return None

    prefixes = ATHLETE_PAGE_EVENT_PREFIXES.get(event_display_name)
    if not prefixes:
        return None

    url = f"https://www.athletic.net/athlete/{athlete_id}/track-and-field/"
    try:
        driver.get(url)
        WebDriverWait(driver, 15).until(lambda d:
            d.find_elements(By.CSS_SELECTOR, "tr.ng-star-inserted") or
            d.find_elements(By.CSS_SELECTOR, "h4")
        )
        soup = BeautifulSoup(driver.page_source, "html.parser")

        is_field = is_field_event(event_display_name)
        best_val = None
        best_str = None

        for table in soup.find_all("table", class_="histEvent"):
            h5 = table.find("h5", class_="bold")
            if not h5:
                continue
            h5_text = h5.get_text(strip=True)
            if "relay" in h5_text.lower() or "split" in h5_text.lower():
                continue

            # Check if this table matches any of our prefixes
            matched = any(
                h5_text.strip().lower().startswith(p.lower())
                for p in prefixes
            )
            if not matched:
                continue

            for r in table.find_all("tr", class_="ng-star-inserted"):
                tds = r.find_all("td")
                if len(tds) < 3:
                    continue
                span = tds[2].find("span", class_="ng-star-inserted")
                if not span:
                    continue
                raw = span.get_text(strip=True).rstrip("h")
                if is_field:
                    val = parse_distance_to_inches(raw)
                    if val and (best_val is None or val > best_val):
                        best_val = val
                        best_str = raw
                else:
                    val = parse_time_to_seconds(raw)
                    if val and (best_val is None or val < best_val):
                        best_val = val
                        best_str = raw

        return best_str
    except Exception:
        return None


# ---------------------------------------------------------------------------
# MAIN ENTRY POINT
# ---------------------------------------------------------------------------

def _pad_3200(mark):
    """9:13.32 → 09:13.32  (only for 3200m times starting with 8 or 9)."""
    if mark and re.match(r"^[89]:", mark):
        return "0" + mark
    return mark


def run_meet_scrape(meet_id, gender, selected_events, status_callback=None):
    """
    Orchestrates the full scrape.

    status_callback(message: str, progress: int 0-100)

    Returns (csv_string, error_message).
    If successful, csv_string is the CSV content and error_message is None.
    On failure, csv_string is None and error_message describes what went wrong.
    """

    def cb(msg, pct=None):
        if status_callback:
            status_callback(msg, pct)

    driver = None

    try:
        driver = make_driver()

        # ── 1. Get team list ──────────────────────────────────────────────
        cb("Fetching teams from meet page...", 2)
        teams = scrape_meet_teams(driver, meet_id, status_callback=lambda m, p=None: cb(m, p))

        if not teams:
            return None, "No teams found for this meet ID. Check that the meet ID is correct."

        cb(f"Found {len(teams)} team(s). Scraping event records...", 5)

        # ── 2. Scrape each team's event-records page ──────────────────────
        all_athletes = {}   # athlete_id/relay_key → data
        num_teams = len(teams)

        for i, (team_id, team_name) in enumerate(teams):
            pct = 5 + int((i / num_teams) * 65)   # 5 → 70 %
            cb(f"Scraping team {i+1}/{num_teams}: {team_name}...", pct)

            url = (
                f"https://www.athletic.net/team/{team_id}"
                f"/track-and-field-outdoor/{SEASON_YEAR}/event-records"
            )
            driver.get(url)

            try:
                WebDriverWait(driver, 20).until(lambda d:
                    d.find_elements(By.CSS_SELECTOR, "tr.EventHeader") or
                    d.find_elements(By.CSS_SELECTOR, "tr.ng-star-inserted") or
                    d.find_elements(By.CSS_SELECTOR, "h3")
                )
            except Exception:
                pass
            time.sleep(1.5)

            soup = BeautifulSoup(driver.page_source, "html.parser")

            # Override placeholder name with the authoritative name from this page.
            better_name = _team_name_from_event_records_soup(soup, team_id)
            if better_name:
                team_name = better_name
                # Also patch the teams list so the status message stays correct.
                teams[i] = (team_id, team_name)

            team_athletes = parse_team_events_for_meet(
                soup, gender, selected_events, team_name
            )

            # Merge: prefer the entry that already exists (first team encountered wins)
            for aid, data in team_athletes.items():
                if aid not in all_athletes:
                    all_athletes[aid] = data
                else:
                    # Merge events without overwriting existing ones
                    for ev, ev_data in data["events"].items():
                        if ev not in all_athletes[aid]["events"]:
                            all_athletes[aid]["events"][ev] = ev_data

            time.sleep(random.uniform(1.0, 2.0))

        # ── 3. Fallback: fetch lifetime PRs for non-PB individual entries ─
        non_pb_list = [
            (aid, ev)
            for aid, data in all_athletes.items()
            if not aid.startswith("relay_")
            for ev, ev_data in data["events"].items()
            if not ev_data["is_pb"] and ev not in RELAY_EVENTS
        ]

        if non_pb_list:
            cb(f"Fetching lifetime PRs for {len(non_pb_list)} non-PB entries...", 70)

        for idx, (aid, ev) in enumerate(non_pb_list):
            pct = 70 + int((idx / len(non_pb_list)) * 25)   # 70 → 95 %
            if idx % 5 == 0:
                cb(
                    f"Fetching lifetime PRs... ({idx+1}/{len(non_pb_list)})",
                    pct
                )
            pr = scrape_athlete_lifetime_pr(driver, aid, ev)
            if pr:
                all_athletes[aid]["events"][ev]["mark"] = pr
            time.sleep(random.uniform(1.2, 2.0))

        # ── 4. Build CSV ──────────────────────────────────────────────────
        cb("Building CSV...", 97)

        # Keep relay events at the end so individual columns come first
        individual_events = [e for e in selected_events if e not in RELAY_EVENTS]
        relay_events      = [e for e in selected_events if e in RELAY_EVENTS]
        event_columns     = individual_events + relay_events

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["Athlete Name", "Team", "Gender", "Grade"] + event_columns)

        for aid, data in all_athletes.items():
            if not data["events"]:
                continue

            if aid.startswith("relay_"):
                # Relay row: just show team name, no hyperlink
                row = [data["name"], data["team"], data["gender"], ""]
            else:
                safe_name  = data["name"].replace('"', "'")
                stored_url = data.get(
                    "url",
                    f"https://www.athletic.net/athlete/{aid}/track-and-field"
                )
                hyperlink = f'=HYPERLINK("{stored_url}/", "{safe_name}")'
                row = [hyperlink, data["team"], data["gender"], data["grade"]]

            for ev in event_columns:
                mark = data["events"].get(ev, {}).get("mark", "")
                if ev == "3200m" and mark:
                    mark = _pad_3200(mark)
                row.append(mark)

            writer.writerow(row)

        cb("Done!", 100)
        return output.getvalue(), None

    except Exception as e:
        return None, str(e)

    finally:
        if driver is not None:
            driver.quit()