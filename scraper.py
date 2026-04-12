"""
Scraper for athletic.net team event-records pages.
Target URL: https://www.athletic.net/team/{id}/track-and-field-outdoor/2026/event-records

Parses:
  - Team name
  - Top 3 marks per individual event per gender (1 for relays)
  - Both Boys and Girls from the same page

Does NOT use individual athlete pages.
"""

import re
import time
import random
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.chrome import ChromeDriverManager
from bs4 import BeautifulSoup

from database import (
    get_db, get_events_for_gender, RELAY_EVENTS, FIELD_EVENTS,
    event_header_matches, is_field_event
)

SEASON_YEAR = 2026


# ---------------------------
# DRIVER SETUP
# ---------------------------

def make_driver():
    opts = Options()
    opts.add_argument("--headless=new")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--log-level=3")
    opts.add_argument("--window-size=1920,1080")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
    driver = webdriver.Chrome(
        service=Service(ChromeDriverManager().install()),
        options=opts
    )
    driver.execute_cdp_cmd("Network.enable", {})
    driver.execute_cdp_cmd("Network.setBlockedURLs", {"urls": [
        "*.png", "*.jpg", "*.gif", "*.svg", "*.woff", "*.woff2",
        "*.ttf", "*.css", "*.ico", "googletagmanager.com/*",
        "google-analytics.com/*", "doubleclick.net/*"
    ]})
    return driver


# ---------------------------
# VALUE PARSING
# ---------------------------

def parse_time_to_seconds(raw):
    """
    Convert a track time string like '4:26.12', '11.11', '43.35' to float seconds.
    Returns None if unparseable.
    """
    s = raw.strip().rstrip("h").strip()
    # Remove wind reading e.g. " (0.0)"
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
    """
    Convert a field event mark like "44' 7\"" or "5' 10\"" to float inches.
    Also handles fractional inches like "44' 7.5\"".
    Returns None if unparseable.
    """
    s = raw.strip()
    # Remove wind reading
    s = re.sub(r'\s*\(.*?\)', '', s).strip()
    # Match patterns like:  44' 7"  or  44' 7.5"  or  5' 10"
    m = re.match(r"(\d+)'\s*([\d.]+)\"?", s)
    if m:
        feet = int(m.group(1))
        inches = float(m.group(2))
        return feet * 12.0 + inches
    # Some marks might be feet only e.g. "44'"
    m2 = re.match(r"(\d+)'$", s)
    if m2:
        return int(m2.group(1)) * 12.0
    return None


def extract_mark_text(td):
    """
    Given the <td> that contains the result link, extract the raw mark text.
    E.g. <td><a href="..."> 11.11 </a></td>  →  "11.11"
    """
    a = td.find("a")
    if a:
        # Get only direct text, ignoring child spans (e.g. wind reading spans)
        text_parts = [t for t in a.strings]
        if text_parts:
            return text_parts[0].strip()
    return td.get_text(strip=True)


# ---------------------------
# PAGE PARSING
# ---------------------------

def parse_event_records_page(soup):
    """
    Parse an event-records BeautifulSoup page and return:
    {
      'team_name': str,
      'M': { event_display_name: [(athlete_name, grade, mark_str, sort_value), ...], ... },
      'F': { ... }
    }

    sort_value is seconds for track events, inches for field events.
    For field events, we store the raw inches (higher = better).
    """
    result = {
        'team_name': None,
        'M': {},
        'F': {},
    }

    # --- Team name ---
    # Look for <a href="/team/{id}/track-and-field-outdoor">TeamName</a>
    for a in soup.find_all("a", href=True):
        href = a.get("href", "")
        if re.match(r"^/team/\d+/track-and-field", href) and a.get_text(strip=True):
            result['team_name'] = a.get_text(strip=True)
            break

    # --- Find Men's and Women's sections ---
    # Each section is a <div class="col-xl-6 ..."> containing an <h3> and a <table>
    sections = soup.find_all("div", class_=re.compile(r"col-xl-6"))

    for section in sections:
        h3 = section.find("h3")
        if not h3:
            continue
        
        # Use recursive=False to ignore text inside child tags like jump buttons (<a> tags)
        # which often contain the opposite gender's name.
        h3_text = "".join(h3.find_all(string=True, recursive=False)).strip().lower()
        if "men" in h3_text and "women" not in h3_text:
            gender = "M"
        elif "women" in h3_text:
            gender = "F"
        else:
            continue

        events_for_gender = get_events_for_gender(gender)
        parsed = {}

        table = section.find("table")
        if not table:
            continue

        tbody = table.find("tbody")
        if not tbody:
            continue

        rows = tbody.find_all("tr", recursive=False)

        current_event_display = None  # which of our events we're currently under
        current_count = 0             # how many athletes collected for this event
        current_limit = 10             # 1 for relays, 3 for individuals

        for row in rows:
            classes = row.get("class", [])

            # --- Event header row ---
            if "EventHeader" in classes:
                span = row.find("span", class_="sticky-cell")
                header_text = span.get_text(strip=True) if span else row.get_text(strip=True)

                # Try to match this header to one of our display events
                matched = None
                for ev in events_for_gender:
                    if event_header_matches(header_text, ev):
                        # For Shot Put, only take the first variant we encounter
                        if ev in parsed and ev in ("Shot Put", "Discus"):
                            matched = None  # skip subsequent weight variants
                            break
                        matched = ev
                        break

                current_event_display = matched
                if matched:
                    if matched not in parsed:
                        parsed[matched] = []
                    current_count = len(parsed[matched])
                    current_limit = 1 if matched in RELAY_EVENTS else 10
                continue

            # --- Individual result row ---
            if "resultIndividual" in classes and current_event_display:
                if current_count >= current_limit:
                    continue

                tds = row.find_all("td", recursive=False)
                if len(tds) < 7:
                    continue

                # Extract grade (index 2)
                grade = tds[2].get_text(strip=True) if len(tds) > 2 else ""

                # Extract athlete name (index 4 — athlete-name td)
                name_td = row.find("td", class_=re.compile(r"athlete-name"))
                if not name_td:
                    continue
                name_a = name_td.find("a")
                if not name_a:
                    continue
                athlete_name = name_a.get_text(strip=True)

                # Extract mark — it's in the <td> that contains an <a href="/result/...">
                mark_str = None
                sort_val = None
                for td in tds:
                    a_tag = td.find("a", href=re.compile(r"/result/"))
                    if a_tag:
                        raw = extract_mark_text(td)
                        if raw:
                            mark_str = raw
                            if is_field_event(current_event_display):
                                sort_val = parse_distance_to_inches(raw)
                            else:
                                sort_val = parse_time_to_seconds(raw)
                        break

                if athlete_name and mark_str:
                    parsed[current_event_display].append(
                        (athlete_name, grade, mark_str, sort_val)
                    )
                    current_count += 1

            # --- Relay result row ---
            elif "resultRelay" in classes and current_event_display:
                if current_count >= current_limit:
                    continue

                # The relay time is in a <td> containing <a href="/result/...">
                # We label this as "Relay Team" for athlete name
                for td in row.find_all("td", recursive=False):
                    a_tag = td.find("a", href=re.compile(r"athletic\.net/result/|^https.*result"))
                    if not a_tag:
                        a_tag = td.find("a", href=re.compile(r"/result/"))
                    if a_tag:
                        raw = extract_mark_text(td)
                        if raw and (re.match(r"[\d:.]+", raw)):
                            sort_val = parse_time_to_seconds(raw)
                            parsed[current_event_display].append(
                                ("Relay Team", "", raw, sort_val)
                            )
                            current_count += 1
                        break

        result[gender] = parsed

    return result


# ---------------------------
# MAIN SCRAPE FUNCTION
# ---------------------------

def scrape_team(team_id, athletic_net_id, gender_code, status_callback=None):
    """
    Scrape both Boys and Girls (or just one gender) from the event-records page
    for a team. Saves results to athlete_prs and updates the team name in DB.

    gender_code: "M", "F", or "B" (both)
    """
    def log(msg):
        if status_callback:
            status_callback(msg)
        print(msg)

    url = f"https://www.athletic.net/team/{athletic_net_id}/track-and-field-outdoor/{SEASON_YEAR}/event-records"
    log(f"Scraping {url}")

    driver = make_driver()
    soup = None

    for attempt in range(3):
        try:
            driver.get(url)
            # Wait for Angular — look for result rows or a "no results" indicator
            WebDriverWait(driver, 25).until(lambda d:
                d.find_elements(By.CSS_SELECTOR, "tr.ng-star-inserted") or
                d.find_elements(By.CSS_SELECTOR, "tr.EventHeader") or
                d.find_elements(By.CSS_SELECTOR, ".no-results, .empty-state, h3")
            )
            time.sleep(2.5)  # extra wait for full Angular render
            soup = BeautifulSoup(driver.page_source, "html.parser")
            break
        except Exception as e:
            log(f"  Attempt {attempt + 1} failed: {e}")
            if attempt < 2:
                time.sleep(random.uniform(5.0, 8.0))

    driver.quit()

    if not soup:
        log(f"  Failed to load page for team {athletic_net_id}")
        return 0

    parsed = parse_event_records_page(soup)

    # Update team name in DB if we found one
    if parsed['team_name']:
        conn = get_db()
        conn.execute(
            "UPDATE teams SET name = ? WHERE id = ?",
            (parsed['team_name'], team_id)
        )
        conn.commit()
        conn.close()
        log(f"  Team name: {parsed['team_name']}")

    # Determine which genders to save
    genders_to_save = []
    if gender_code == "B":
        genders_to_save = ["M", "F"]
    else:
        genders_to_save = [gender_code]

    total_inserted = 0

    # Purge saved event orders for this team's league so stale athlete IDs
    # (from the previous athlete_prs rows) don't cause empty results after re-sync.
    conn = get_db()
    try:
        league_row = conn.execute("SELECT league_id FROM teams WHERE id = ?", (team_id,)).fetchone()
        if league_row:
            league_id = league_row["league_id"]
            meet_ids = [r["id"] for r in conn.execute(
                "SELECT id FROM dual_meets WHERE league_id = ?", (league_id,)
            ).fetchall()]
            finals_row = conn.execute("SELECT id FROM finals WHERE league_id = ?", (league_id,)).fetchone()
            for mid in meet_ids:
                conn.execute("DELETE FROM dual_meet_event_orders WHERE meet_id = ?", (mid,))
            if finals_row:
                conn.execute("DELETE FROM finals_event_orders WHERE finals_id = ?", (finals_row["id"],))
            conn.commit()
            log(f"  Cleared stale event orders for league {league_id}")
    finally:
        conn.close()

    for g in genders_to_save:
        events_data = parsed.get(g, {})
        conn = get_db()
        try:
            # Clear existing records for this team/gender
            conn.execute(
                "DELETE FROM athlete_prs WHERE team_id = ? AND gender = ?",
                (team_id, g)
            )
            inserted = 0
            for event_display, athletes in events_data.items():
                for (name, grade, mark_str, sort_val) in athletes:
                    conn.execute(
                        """INSERT INTO athlete_prs
                           (team_id, event_name, gender, athlete_name, grade, pr_time, pr_seconds)
                           VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (team_id, event_display, g, name, grade, mark_str, sort_val)
                    )
                    inserted += 1
            conn.commit()
            log(f"  Saved {inserted} records for {g}")
            total_inserted += inserted
        finally:
            conn.close()

    return total_inserted


def scrape_event_for_teams(team_ids, athletic_net_ids, event_name, gender_code, status_callback=None):
    """
    Re-scrape the full event-records page for each team and update only the
    specified event/gender in the DB.
    """
    def log(msg):
        if status_callback:
            status_callback(msg)
        print(msg)

    for team_id, athletic_net_id in zip(team_ids, athletic_net_ids):
        log(f"  Syncing {event_name} ({gender_code}) for team {athletic_net_id}")

        url = f"https://www.athletic.net/team/{athletic_net_id}/track-and-field-outdoor/{SEASON_YEAR}/event-records"
        driver = make_driver()
        soup = None

        for attempt in range(3):
            try:
                driver.get(url)
                WebDriverWait(driver, 25).until(lambda d:
                    d.find_elements(By.CSS_SELECTOR, "tr.ng-star-inserted") or
                    d.find_elements(By.CSS_SELECTOR, "tr.EventHeader") or
                    d.find_elements(By.CSS_SELECTOR, ".no-results, .empty-state, h3")
                )
                last_count = 0
                for _ in range(15):
                    driver.execute_script("window.scrollTo(0, document.body.scrollHeight)")
                    time.sleep(0.6)
                    count = len(driver.find_elements(By.CSS_SELECTOR, "tr.EventHeader"))
                    if count > 0 and count == last_count:
                        break
                    last_count = count
                time.sleep(1.0)
                soup = BeautifulSoup(driver.page_source, "html.parser")
                break
            except Exception as e:
                log(f"    Attempt {attempt + 1} failed: {e}")
                if attempt < 2:
                    time.sleep(random.uniform(5.0, 8.0))

        driver.quit()

        if not soup:
            log(f"    Could not load page for {athletic_net_id}")
            continue

        parsed = parse_event_records_page(soup)

        # Update team name while we're here
        if parsed['team_name']:
            conn = get_db()
            conn.execute("UPDATE teams SET name = ? WHERE id = ?", (parsed['team_name'], team_id))
            conn.commit()
            conn.close()

        genders = ["M", "F"] if gender_code == "B" else [gender_code]
        for g in genders:
            athletes = parsed.get(g, {}).get(event_name, [])
            conn = get_db()
            try:
                conn.execute(
                    "DELETE FROM athlete_prs WHERE team_id = ? AND gender = ? AND event_name = ?",
                    (team_id, g, event_name)
                )
                for (name, grade, mark_str, sort_val) in athletes:
                    conn.execute(
                        """INSERT INTO athlete_prs
                           (team_id, event_name, gender, athlete_name, grade, pr_time, pr_seconds)
                           VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (team_id, event_name, g, name, grade, mark_str, sort_val)
                    )
                conn.commit()
                # Clear saved event orders for this event so stale athlete IDs
                # don't cause empty results — they'll be recomputed from fresh IDs
                league_row = conn.execute("SELECT league_id FROM teams WHERE id = ?", (team_id,)).fetchone()
                if league_row:
                    league_id = league_row["league_id"]
                    meet_ids = [r["id"] for r in conn.execute(
                        "SELECT id FROM dual_meets WHERE league_id = ?", (league_id,)
                    ).fetchall()]
                    finals_row = conn.execute("SELECT id FROM finals WHERE league_id = ?", (league_id,)).fetchone()
                    for mid in meet_ids:
                        conn.execute(
                            "DELETE FROM dual_meet_event_orders WHERE meet_id = ? AND event_name = ? AND gender = ?",
                            (mid, event_name, g)
                        )
                    if finals_row:
                        conn.execute(
                            "DELETE FROM finals_event_orders WHERE finals_id = ? AND event_name = ? AND gender = ?",
                            (finals_row["id"], event_name, g)
                        )
                    conn.commit()
            finally:
                conn.close()

        time.sleep(random.uniform(2.0, 3.5))