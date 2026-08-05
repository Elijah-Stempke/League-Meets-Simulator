"""
College XC Scraper for athletic.net
Given a college team ID, scrapes all athletes from their cross-country
season-bests page, then pulls each athlete's high-school PRs for
selected events from their individual /high-school pages.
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

from scraper import (
    make_driver,
    parse_time_to_seconds,
    parse_distance_to_inches,
)
from database import is_field_event

from config import xc_season as COLLEGE_XC_SEASON

# Events that come from the XC bio page (not TF)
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

# histEvent h5 prefixes for track & field bio
TF_EVENT_PREFIXES = {
    "100m":         ["100 Meters"],
    "200m":         ["200 Meters"],
    "400m":         ["400 Meters"],
    "800m":         ["800 Meters"],
    "1600m":        ["1600 Meters", "1 Mile"],
    "3200m":        ["3200 Meters", "2 Miles"],
    "110m Hurdles": ["110m Hurdles", "110 Meter Hurdles"],
    "100m Hurdles": ["100m Hurdles", "100 Meter Hurdles"],
    "300m Hurdles": ["300m Hurdles", "300 Meter Hurdles"],
    "Shot Put":     ["Shot Put"],
    "Discus":       ["Discus"],
    "High Jump":    ["High Jump"],
    "Long Jump":    ["Long Jump"],
    "Triple Jump":  ["Triple Jump"],
}

# histEvent h5 prefixes for cross-country bio
XC_EVENT_PREFIXES = {
    "3 Mile XC": ["3 Miles", "3 Mile"],
    "5000m XC":  ["5000 Meters", "5,000 Meters"],
}


# ---------------------------------------------------------------------------
# STEP 1 — Scrape athletes from the college XC season-bests page
# ---------------------------------------------------------------------------

def scrape_college_athletes(driver, team_id, gender, status_callback=None):
    """
    Returns (college_name, [(athlete_id, athlete_name, athlete_url), ...])
    """
    url = (
        f"https://www.athletic.net/team/{team_id}"
        f"/cross-country/{COLLEGE_XC_SEASON}/season-bests"
    )
    if status_callback:
        status_callback("Loading college XC page...", 2)

    driver.get(url)
    try:
        WebDriverWait(driver, 25).until(
            EC.presence_of_element_located(
                (By.CSS_SELECTOR, "a[href*='/athlete/'][href*='/cross-country']")
            )
        )
    except Exception:
        pass
    time.sleep(2)

    soup = BeautifulSoup(driver.page_source, "html.parser")

    # ── College name from page title ──────────────────────────────────────
    _NAME_STRIP = ("season bests:", "season bests -", "season bests :")

    def _clean_college_name(text):
        t = text.strip()
        lower = t.lower()
        for prefix in _NAME_STRIP:
            if lower.startswith(prefix):
                t = t[len(prefix):].strip()
                break
        return t

    college_name = f"Team {team_id}"
    title_tag = soup.find("title")
    if title_tag:
        title_text = title_tag.get_text(strip=True)
        for sep in (" - ", " | "):
            if sep in title_text:
                candidate = _clean_college_name(title_text.split(sep)[0])
                if candidate and len(candidate) > 2:
                    college_name = candidate
                    break
    # Also try h1/h2 if title didn't give us a clean name
    if college_name == f"Team {team_id}":
        for tag in ("h1", "h2"):
            el = soup.find(tag)
            if el:
                candidate = _clean_college_name(el.get_text(strip=True))
                if candidate and len(candidate) > 2:
                    college_name = candidate
                    break

    # ── Collect athlete IDs for selected gender ───────────────────────────
    athletes = []
    seen = set()

    for section in soup.find_all("div", class_="gender-section"):
        h4 = section.find("h4")
        if not h4:
            continue
        h4_text = h4.get_text(strip=True).lower()

        if gender == "M":
            if "womens" in h4_text or "mens" not in h4_text:
                continue
        else:  # F
            if "womens" not in h4_text:
                continue

        for a in section.find_all("a", href=re.compile(r"/athlete/\d+/cross-country")):
            m = re.search(r"/athlete/(\d+)/cross-country", a.get("href", ""))
            if not m:
                continue
            athlete_id = m.group(1)
            if athlete_id in seen:
                continue
            seen.add(athlete_id)
            name = a.get_text(strip=True)
            if not name:
                continue
            athlete_url = f"https://www.athletic.net/athlete/{athlete_id}/cross-country"
            athletes.append((athlete_id, name, athlete_url))

    return college_name, athletes


# ---------------------------------------------------------------------------
# STEP 2 — Parse a /high-school page's histEvent tables for best marks
# ---------------------------------------------------------------------------

def _parse_hs_marks(soup, selected_events, prefix_map):
    """
    Walk every histEvent table on the page and return the best mark per
    selected event as {event_name: mark_str}.  Events with no data are
    absent from the returned dict.
    """
    marks = {}

    for table in soup.find_all("table", class_="histEvent"):
        h5 = table.find("h5", class_="bold")
        if not h5:
            continue
        h5_text = h5.get_text(strip=True)

        # Skip relay / split tables
        if "relay" in h5_text.lower() or "split" in h5_text.lower():
            continue

        # Match to a selected event
        matched_ev = None
        for ev in selected_events:
            prefixes = prefix_map.get(ev, [])
            if any(h5_text.strip().lower().startswith(p.lower()) for p in prefixes):
                matched_ev = ev
                break
        if not matched_ev:
            continue

        is_field = is_field_event(matched_ev)
        best_val = None
        best_str = None

        for row in table.find_all("tr", class_="ng-star-inserted"):
            tds = row.find_all("td")
            if len(tds) < 3:
                continue
            # Mark lives in the first ng-star-inserted span inside tds[2]
            span = tds[2].find("span", class_="ng-star-inserted")
            if not span:
                continue
            raw = span.get_text(strip=True).rstrip("h")
            if not raw:
                continue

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

        if best_str:
            marks[matched_ev] = best_str

    return marks


def _hs_school_from_soup(soup, college_name=""):
    """
    Find the high-school team name from a /high-school page.

    The HS team link appears as:
        <a href="/team/{id}/track-and-field-outdoor">School Name</a>

    We filter out two categories of false positives that appear on the page:
      1. The athlete's current college team link (same href pattern, appears
         in the profile header) — excluded by matching against college_name.
      2. Ordinal ranking text ("1st", "2nd", "3rd" etc.) that somehow ends
         up inside matching links elsewhere on the page.
    """
    _ordinal = re.compile(r"^\d+(st|nd|rd|th)$", re.IGNORECASE)

    for a in soup.find_all(
        "a", href=re.compile(r"/team/\d+/track-and-field-outdoor")
    ):
        name = a.get_text(strip=True)
        if not name or len(name) <= 2:
            continue
        # Skip ordinal garbage ("1st", "2nd", "3rd", ...)
        if _ordinal.match(name):
            continue
        # Skip the college's own team link
        if college_name and name.lower() == college_name.lower():
            continue
        return name

    return ""


def _url_is_hs(url):
    """Return True only if the page stayed on the /high-school path."""
    clean = url.rstrip("/").split("?")[0]
    return clean.endswith("/high-school")


# ---------------------------------------------------------------------------
# STEP 3 — Visit an athlete's TF and (optionally) XC high-school pages
# ---------------------------------------------------------------------------

def scrape_athlete_hs_prs(driver, athlete_id, selected_tf_events, selected_xc_events, college_name=""):
    """
    Returns (hs_school: str, all_marks: dict {event_name: str | None})

    A value of None means the athlete had no /high-school page (redirected).
    A missing key means we found no matching table/mark.

    The HS school name lives on the TF /high-school page, so we always
    visit that page regardless of which events were selected.
    """
    hs_school = ""
    all_marks = {}

    # ── Track & Field /high-school — always visit (school name lives here) ─
    tf_url = f"https://www.athletic.net/athlete/{athlete_id}/track-and-field/high-school"
    driver.get(tf_url)
    try:
        WebDriverWait(driver, 15).until(lambda d:
            d.find_elements(By.CSS_SELECTOR, "table.histEvent") or
            d.find_elements(By.CSS_SELECTOR, ".DataTable")
        )
    except Exception:
        pass
    time.sleep(1)

    if not _url_is_hs(driver.current_url):
        # Redirected — no HS TF data at all
        for ev in selected_tf_events:
            all_marks[ev] = None
        # hs_school stays "" — we'll try XC page below if applicable
    else:
        soup = BeautifulSoup(driver.page_source, "html.parser")
        # School name is on this page
        hs_school = _hs_school_from_soup(soup, college_name)
        # Parse TF marks only for the events the user selected
        if selected_tf_events:
            tf_marks = _parse_hs_marks(soup, selected_tf_events, TF_EVENT_PREFIXES)
            all_marks.update(tf_marks)

    # ── Cross-Country /high-school — only if XC events requested ──────────
    if selected_xc_events:
        xc_url = f"https://www.athletic.net/athlete/{athlete_id}/cross-country/high-school"
        driver.get(xc_url)
        try:
            WebDriverWait(driver, 15).until(lambda d:
                d.find_elements(By.CSS_SELECTOR, "table.histEvent") or
                d.find_elements(By.CSS_SELECTOR, ".DataTable")
            )
        except Exception:
            pass
        time.sleep(1)

        if not _url_is_hs(driver.current_url):
            for ev in selected_xc_events:
                all_marks[ev] = None
        else:
            soup = BeautifulSoup(driver.page_source, "html.parser")
            # Fall back to XC page for school name only if TF page didn't have it
            if not hs_school:
                hs_school = _hs_school_from_soup(soup, college_name)
            xc_marks = _parse_hs_marks(soup, selected_xc_events, XC_EVENT_PREFIXES)
            all_marks.update(xc_marks)

    return hs_school, all_marks


# ---------------------------------------------------------------------------
# MAIN ENTRY POINT
# ---------------------------------------------------------------------------

def run_college_scrape(team_ids, gender, selected_events, status_callback=None):
    """
    Orchestrates scraping for one or more college team IDs sequentially,
    combining all athletes into a single CSV.

    team_ids: list of str
    status_callback(message: str, progress: int 0-100)

    Returns (csv_string, error_message).
    """

    def cb(msg, pct=None):
        if status_callback:
            status_callback(msg, pct)

    # Split selected events into TF vs XC
    selected_tf = [e for e in selected_events if e not in XC_EVENTS]
    selected_xc = [e for e in selected_events if e in XC_EVENTS]

    # Preserve column order: TF first, then XC
    tf_cols = [e for e in selected_events if e not in XC_EVENTS]
    xc_cols = [e for e in selected_events if e in XC_EVENTS]
    event_columns = tf_cols + xc_cols

    driver = make_driver()

    try:
        all_results = []  # (athlete_id, name, athlete_url, college_name, hs_school, marks)
        n_teams = len(team_ids)

        for t_idx, team_id in enumerate(team_ids):
            # Each team gets an equal slice of 0–95 % progress
            t_start = int((t_idx / n_teams) * 95)
            t_end   = int(((t_idx + 1) / n_teams) * 95)

            def team_cb(msg, pct=None, _s=t_start, _e=t_end):
                if pct is not None:
                    mapped = _s + int((pct / 100) * (_e - _s))
                    cb(msg, mapped)
                else:
                    cb(msg)

            # ── 1. Get athlete list for this team ─────────────────────────
            team_cb(f"[{t_idx+1}/{n_teams}] Loading college XC page...", 2)
            college_name, athletes = scrape_college_athletes(
                driver, team_id, gender,
                status_callback=lambda m, p=None, tcb=team_cb: tcb(m, p)
            )

            if not athletes:
                team_cb(
                    f"[{t_idx+1}/{n_teams}] No athletes found for team {team_id} "
                    f"— skipping.", 100
                )
                continue

            team_cb(
                f"[{t_idx+1}/{n_teams}] {college_name}: "
                f"{len(athletes)} athlete(s) found. Scraping HS PRs...", 8
            )

            # ── 2. Scrape each athlete's HS pages ─────────────────────────
            n = len(athletes)
            for i, (athlete_id, name, athlete_url) in enumerate(athletes):
                pct = 8 + int((i / n) * 87)
                if i % 3 == 0 or i == 0:
                    team_cb(
                        f"[{t_idx+1}/{n_teams}] {college_name} — "
                        f"{i+1}/{n}: {name}...", pct
                    )

                hs_school, marks = scrape_athlete_hs_prs(
                    driver, athlete_id, selected_tf, selected_xc, college_name
                )
                all_results.append(
                    (athlete_id, name, athlete_url, college_name, hs_school, marks)
                )
                time.sleep(random.uniform(1.0, 1.8))

        if not all_results:
            return None, "No athletes found across any of the provided team IDs."

        # ── 3. Build combined CSV ─────────────────────────────────────────
        cb("Building CSV...", 97)

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["Athlete Name", "College", "High School"] + event_columns)

        for athlete_id, name, athlete_url, college_name, hs_school, marks in all_results:
            safe_name = name.replace('"', "'")
            hyperlink = f'=HYPERLINK("{athlete_url}", "{safe_name}")'
            row = [hyperlink, college_name, hs_school]
            for ev in event_columns:
                if ev in marks:
                    val = marks[ev]
                    row.append("N/A" if val is None else val)
                else:
                    row.append("")
            writer.writerow(row)

        cb("Done!", 100)
        return output.getvalue(), None

    except Exception as e:
        return None, str(e)

    finally:
        driver.quit()