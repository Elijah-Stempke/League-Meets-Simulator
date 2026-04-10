import time
import random
import re
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.chrome import ChromeDriverManager
from bs4 import BeautifulSoup

from database import (
    get_db, ATHLETIC_NET_EVENT_MAP, RELAY_EVENTS,
    EVENTS_BOYS, EVENTS_GIRLS, get_events_for_gender
)

# ---------------------------
# DRIVER SETUP
# ---------------------------

def make_driver():
    chrome_options = Options()
    chrome_options.add_argument("--headless=new")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--log-level=3")
    chrome_options.add_argument("--window-size=1920,1080")
    driver = webdriver.Chrome(
        service=Service(ChromeDriverManager().install()),
        options=chrome_options
    )
    driver.execute_cdp_cmd("Network.enable", {})
    driver.execute_cdp_cmd("Network.setBlockedURLs", {"urls": [
        "*.png", "*.jpg", "*.gif", "*.svg", "*.woff", "*.woff2",
        "*.ttf", "*.css", "*.ico", "googletagmanager.com/*",
        "google-analytics.com/*", "doubleclick.net/*"
    ]})
    return driver

# ---------------------------
# VERIFY TEAM ID
# Returns team name string if valid, None if not found
# ---------------------------

def verify_team_id(athletic_net_id):
    driver = make_driver()
    try:
        url = f"https://www.athletic.net/team/{athletic_net_id}/track-and-field"
        driver.get(url)
        WebDriverWait(driver, 10).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "h2, h1"))
        )
        soup = BeautifulSoup(driver.page_source, "html.parser")
        # Try to find team name
        for selector in ["h2.mb-0 a", "h1", "h2"]:
            el = soup.select_one(selector)
            if el:
                name = el.get_text(strip=True)
                if name:
                    return name
        return None
    except Exception:
        return None
    finally:
        driver.quit()

# ---------------------------
# TIME HELPERS
# ---------------------------

def time_to_seconds(time_str):
    """Convert M:SS.xx or SS.xx string to float seconds."""
    cleaned = time_str.strip().rstrip("h")
    parts = cleaned.split(":")
    try:
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        elif len(parts) == 1:
            return float(parts[0])
    except ValueError:
        return None
    return None

# ---------------------------
# SEASON BEST PARSING
# Pulls from the team's track results page (season bests tab)
# ---------------------------

def get_team_season_bests(driver, athletic_net_id, gender_code):
    """
    Load a team's track-and-field season bests page and return
    {event_display_name: [(athlete_name, grade, time_str, seconds), ...]}
    with up to top 3 athletes per event (or 1 for relays).
    """
    gender_param = "m" if gender_code == "M" else "f"
    url = (
        f"https://www.athletic.net/team/{athletic_net_id}/track-and-field"
        f"?season=2025&gender={gender_param}"
    )

    for attempt in range(3):
        try:
            driver.get(url)
            WebDriverWait(driver, 20).until(lambda d:
                d.find_elements(By.CSS_SELECTOR, "tr.ng-star-inserted") or
                d.find_elements(By.CSS_SELECTOR, "div.no-results")
            )
            time.sleep(1.5)
            break
        except Exception:
            if attempt == 2:
                return {}
            time.sleep(random.uniform(4.0, 6.0))

    soup = BeautifulSoup(driver.page_source, "html.parser")
    events = get_events_for_gender(gender_code)
    results = {}

    for event_display in events:
        anet_name = ATHLETIC_NET_EVENT_MAP.get(event_display, event_display)
        is_relay = event_display in RELAY_EVENTS
        limit = 1 if is_relay else 3

        athletes = _parse_event_from_team_page(soup, anet_name, limit)
        if athletes:
            results[event_display] = athletes

    return results


def _parse_event_from_team_page(soup, event_name, limit):
    """
    Find an event section on the team season bests page and
    return up to `limit` athletes as (name, grade, time_str, seconds).
    """
    # Team page uses section headers and result rows
    # Look for a header matching the event name, then collect rows beneath it
    athletes = []

    # Try finding event headers (h5 or similar with event name)
    headers = soup.find_all(["h5", "h4", "h3", "div"], class_=re.compile(r"event|header|title", re.I))

    target_section = None
    for header in headers:
        if header.get_text(strip=True).lower() == event_name.lower():
            target_section = header
            break

    # Fallback: search all tables with a heading matching the event
    if not target_section:
        for table in soup.find_all("table"):
            heading = table.find(["h5", "h4", "caption"])
            if heading and heading.get_text(strip=True).lower() == event_name.lower():
                rows = table.find_all("tr")
                for row in rows:
                    cells = row.find_all("td")
                    if len(cells) < 3:
                        continue
                    entry = _parse_athlete_row(cells)
                    if entry:
                        athletes.append(entry)
                        if len(athletes) >= limit:
                            break
                return athletes

    # If we found a section header, collect sibling rows until next header
    if target_section:
        sibling = target_section.find_next_sibling()
        while sibling and sibling.name not in ["h3", "h4", "h5"]:
            for row in sibling.find_all("tr"):
                cells = row.find_all("td")
                if len(cells) < 3:
                    continue
                entry = _parse_athlete_row(cells)
                if entry:
                    athletes.append(entry)
                    if len(athletes) >= limit:
                        return athletes
            sibling = sibling.find_next_sibling()

    return athletes


def _parse_athlete_row(cells):
    """
    Parse a result table row into (name, grade, time_str, seconds).
    Returns None if parsing fails.
    """
    try:
        # Typical columns: rank | grade | name | time | ... 
        # Try to find a time-looking value
        time_str = None
        name = None
        grade = None

        for cell in cells:
            text = cell.get_text(strip=True)
            # Detect time format M:SS.xx or SS.xx
            if re.match(r"^\d{1,2}:\d{2}\.\d+$", text) or re.match(r"^\d{2,3}\.\d+$", text):
                time_str = text
            # Detect grade (single or double digit between 9-12)
            elif re.match(r"^(9|10|11|12)$", text) and grade is None:
                grade = text
            # Detect name (contains a space, no digits except grade check)
            elif " " in text and not re.search(r"\d", text) and len(text) > 4:
                name = text

        if time_str and name:
            seconds = time_to_seconds(time_str)
            return (name, grade or "", time_str, seconds)
    except Exception:
        pass
    return None

# ---------------------------
# SCRAPE ONE TEAM — BOTH GENDERS
# Saves results directly to DB
# ---------------------------

def scrape_team(team_id, athletic_net_id, gender_code, status_callback=None):
    """
    Scrape season bests for a team and save to athlete_prs table.
    Deletes existing records for this team/gender before inserting fresh ones.
    status_callback(msg): optional callable for progress updates.
    """
    def log(msg):
        if status_callback:
            status_callback(msg)
        print(msg)

    log(f"Starting scrape for team {athletic_net_id} ({gender_code})")
    driver = make_driver()

    try:
        season_bests = get_team_season_bests(driver, athletic_net_id, gender_code)
    finally:
        driver.quit()

    conn = get_db()
    try:
        # Clear existing PRs for this team/gender
        conn.execute(
            "DELETE FROM athlete_prs WHERE team_id = ? AND gender = ?",
            (team_id, gender_code)
        )

        inserted = 0
        for event_display, athletes in season_bests.items():
            for (name, grade, time_str, seconds) in athletes:
                conn.execute(
                    """INSERT INTO athlete_prs
                       (team_id, event_name, gender, athlete_name, grade, pr_time, pr_seconds)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (team_id, event_display, gender_code, name, grade, time_str, seconds)
                )
                inserted += 1

        conn.commit()
        log(f"Saved {inserted} athlete records for team {athletic_net_id} ({gender_code})")
    finally:
        conn.close()

    return inserted


def scrape_event_for_meet(team_ids, athletic_net_ids, event_name, gender_code, status_callback=None):
    """
    Re-scrape a single event for all teams involved in a meet.
    Updates athlete_prs for that event/gender only.
    """
    def log(msg):
        if status_callback:
            status_callback(msg)

    driver = make_driver()
    try:
        for team_id, athletic_net_id in zip(team_ids, athletic_net_ids):
            log(f"Syncing {event_name} for team {athletic_net_id}")
            try:
                gender_param = "m" if gender_code == "M" else "f"
                url = (
                    f"https://www.athletic.net/team/{athletic_net_id}/track-and-field"
                    f"?season=2025&gender={gender_param}"
                )
                driver.get(url)
                WebDriverWait(driver, 20).until(lambda d:
                    d.find_elements(By.CSS_SELECTOR, "tr.ng-star-inserted") or
                    d.find_elements(By.CSS_SELECTOR, "div.no-results")
                )
                time.sleep(1.0)
                soup = BeautifulSoup(driver.page_source, "html.parser")

                anet_name = ATHLETIC_NET_EVENT_MAP.get(event_name, event_name)
                is_relay = event_name in RELAY_EVENTS
                limit = 1 if is_relay else 3
                athletes = _parse_event_from_team_page(soup, anet_name, limit)

                conn = get_db()
                conn.execute(
                    "DELETE FROM athlete_prs WHERE team_id = ? AND gender = ? AND event_name = ?",
                    (team_id, gender_code, event_name)
                )
                for (name, grade, time_str, seconds) in athletes:
                    conn.execute(
                        """INSERT INTO athlete_prs
                           (team_id, event_name, gender, athlete_name, grade, pr_time, pr_seconds)
                           VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (team_id, event_name, gender_code, name, grade, time_str, seconds)
                    )
                conn.commit()
                conn.close()

            except Exception as e:
                log(f"Error scraping {event_name} for {athletic_net_id}: {e}")

            time.sleep(random.uniform(2.0, 3.5))
    finally:
        driver.quit()
