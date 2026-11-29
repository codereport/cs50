#!/usr/bin/env -S uv run

import re
import sys
import time
import threading
import concurrent.futures
import requests
from bs4 import BeautifulSoup
import json
import os
from datetime import datetime

# ANSI colors (only emit when writing to a real terminal).
_USE_COLOR = sys.stdout.isatty()
GREEN = "\033[32m" if _USE_COLOR else ""
RESET = "\033[0m" if _USE_COLOR else ""

# Shared state for the live progress bar. Cities across the (concurrent) fetch
# phases all feed a single cumulative bar, so access is guarded by a lock.
_progress_lock = threading.Lock()
_progress_done = 0
_progress_total = 0


def _progress_reset():
    global _progress_done, _progress_total
    with _progress_lock:
        _progress_done = 0
        _progress_total = 0


def _progress_add(count):
    """Register additional units of work with the shared progress bar."""
    global _progress_total
    with _progress_lock:
        _progress_total += count
        _render_progress()


def _progress_advance(line=None):
    """Increment the completed count, print an optional result line above the
    progress bar, then redraw the bar so it stays pinned at the bottom."""
    global _progress_done
    with _progress_lock:
        _progress_done += 1
        if line is not None:
            # Clear the current (progress bar) line before writing the result.
            sys.stdout.write("\r\033[K" if _USE_COLOR else "\r")
            print(line)
        _render_progress()


def _progress_log(line):
    """Print a line above the (pinned) progress bar without advancing it."""
    with _progress_lock:
        if _progress_total > 0:
            sys.stdout.write("\r\033[K" if _USE_COLOR else "\r")
        print(line)
        _render_progress()


def _progress_finish():
    """Move the cursor off the progress bar line once everything is done."""
    with _progress_lock:
        if _progress_total > 0:
            sys.stdout.write("\n")
            sys.stdout.flush()


def _render_progress():
    if _progress_total <= 0:
        return
    width = 30
    frac = _progress_done / _progress_total
    filled = int(width * frac)
    bar = "█" * filled + "░" * (width - filled)
    sys.stdout.write(
        f"\r  [{bar}] {_progress_done}/{_progress_total} ({frac * 100:4.0f}%)"
    )
    sys.stdout.flush()

# Make progress output appear immediately even when concurrent workers are
# printing (otherwise buffered stdout can hide updates until the end).
try:
    sys.stdout.reconfigure(line_buffering=True)
except Exception:
    pass

# Number of worker threads used for the (network-bound) scraping work.
MAX_WORKERS = 8

# After a full update, serve the generated site on this port so index.html can
# be viewed in a browser. Disable with --no-serve, override with --port N.
SERVE_PORT = 8003

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

# A shared, connection-pooled session. requests.Session is safe to use for
# concurrent GETs from multiple threads.
SESSION = requests.Session()
SESSION.headers.update(HEADERS)
# Allow enough pooled connections for our worker threads. The three top-level
# phases can run concurrently, each with its own pool of MAX_WORKERS threads.
_pool_size = MAX_WORKERS * 3 + 4
_adapter = requests.adapters.HTTPAdapter(pool_connections=_pool_size, pool_maxsize=_pool_size)
SESSION.mount("https://", _adapter)
SESSION.mount("http://", _adapter)

DATA_FILE = "leaderboard_data.json"
HTML_FILE = "index.html"
MAP_SCREENSHOT_FILE = "citystrides_map.png"
PAGES_TO_FETCH = 5 # 12 per page * 5 = 60 runners, enough for top 50
HISTORY_DIR = "history"

GTA_DATA_FILE = "gta_cities_data.json"
GTA_HISTORY_FILE = "gta_history.json"
TORONTO_CITY_ID = "131268"
TORONTO_COMPLETION_DATE = "2026-08-27 14:19:28"
CONOR_USER_ID = "55228"
MAP_URL = f"https://citystrides.com/users/{CONOR_USER_ID}/map"

GTA_CITIES = {
    "131268": "Toronto",
    "38108": "North York",
    "38102": "York",
    "38114": "East York",
    "38121": "Old Toronto",
    "38014": "Etobicoke",
    "37668": "Vaughan",
    "37680": "Markham",
    "38007": "Scarborough",
    "37878": "Richmond Hill",
}

EXTENDED_CITIES = {
    "38936": "Tiny",
    "38950": "Midland",
    "38946": "Penetanguishene",
    "132377": "Barrie",
    "132379": "Hamilton",
    "37902": "Newmarket",
    "37999": "Whitchurch-Stouffville",
    "37870": "Aurora",
}

def clean_name(name):
    # Specific fix for James Salmon
    if "James Salmon" in name and "Purple Runner" in name:
        return "James Salmon"
    return name

def get_runner_location(profile_url):
    if not profile_url:
        return None
        
    # Construct full URL (profile_url is like /users/123/map, we want /users/123)
    # Actually, the profile_url we saved is /users/123/map. 
    # The profile page is /users/123.
    base_url = "https://citystrides.com" + profile_url.replace("/map", "")
    
    try:
        response = SESSION.get(base_url)
        if response.status_code == 200:
            soup = BeautifulSoup(response.content, "html.parser")
            # Look for the location div we found
            # <div class="text-xs text-right truncate text-zinc-600 dark:text-zinc-200">Canada</div>
            location_div = soup.find("div", class_="text-xs text-right truncate text-zinc-600 dark:text-zinc-200")
            if location_div:
                return location_div.get_text(strip=True)
    except Exception as e:
        _progress_log(f"Error fetching location for {base_url}: {e}")
        
    return None

def has_flag(name):
    # Check if name contains any emoji flag
    # This is a simple check, might need refinement
    # Flags are usually 2 regional indicator symbols, but let's just check for non-ascii or specific ranges if needed.
    # Actually, let's just check if there's an emoji.
    # Or simpler: check if the user asked for it. 
    # "for the user without flag emojis suffixes"
    # Let's assume if we find a location, we add it.
    # But we should only do it if they don't have one.
    # Let's check if the name ends with a flag-like character?
    # Easier: just fetch for everyone who doesn't have a flag.
    # How to detect flag?
    # Flags are unicode range 1F1E6-1F1FF.
    for char in name:
        if 0x1F1E6 <= ord(char) <= 0x1F1FF:
            return True
    return False

LOCATION_CACHE_FILE = "runner_locations.json"

def load_location_cache():
    if os.path.exists(LOCATION_CACHE_FILE):
        with open(LOCATION_CACHE_FILE, "r") as f:
            return json.load(f)
    return {}

def save_location_cache(cache):
    with open(LOCATION_CACHE_FILE, "w") as f:
        json.dump(cache, f, indent=2)

def country_to_flag(country):
    if not country:
        return ""
    
    mapping = {
        "United States": "🇺🇸",
        "United Kingdom": "🇬🇧",
        "Canada": "🇨🇦",
        "Deutschland": "🇩🇪",
        "Germany": "🇩🇪",
        "Nederland": "🇳🇱",
        "Netherlands": "🇳🇱",
        "Portugal": "🇵🇹",
        "Australia": "🇦🇺",
        "España": "🇪🇸",
        "Spain": "🇪🇸",
        "België / Belgique / Belgien": "🇧🇪",
        "Belgium": "🇧🇪",
        "France": "🇫🇷",
        "Italy": "🇮🇹",
        "Italia": "🇮🇹",
        "Sweden": "🇸🇪",
        "Sverige": "🇸🇪",
        "Norway": "🇳🇴",
        "Norge": "🇳🇴",
        "Denmark": "🇩🇰",
        "Danmark": "🇩🇰",
        "Finland": "🇫🇮",
        "Suomi": "🇫🇮",
        "Ireland": "🇮🇪",
        "New Zealand": "🇳🇿",
        "Switzerland": "🇨🇭",
        "Schweiz": "🇨🇭",
        "Austria": "🇦🇹",
        "Österreich": "🇦🇹",
        "Poland": "🇵🇱",
        "Polska": "🇵🇱"
    }
    
    return mapping.get(country, country) # Return mapped flag or original text if not found

def _fetch_leaderboard_page(page):
    """Fetch and parse a single leaderboard page into a list of raw runner dicts."""
    _progress_log(f"Fetching page {page}...")
    url = f"https://citystrides.com/users/search?context=leaderboard&page={page}"
    response = SESSION.get(url)
    if response.status_code != 200:
        _progress_log(f"Failed to fetch page {page}: {response.status_code}")
        return []

    soup = BeautifulSoup(response.content, "html.parser")
    cards = soup.find_all("div", class_=lambda c: c and "col-span-1" in c and "bg-white" in c)

    page_runners = []
    for card in cards:
        name_tag = card.find("h3")
        raw_name = name_tag.get_text(strip=True) if name_tag else "Unknown"
        name = clean_name(raw_name)

        link = card.find("a", href=lambda h: h and "/users/" in h)
        profile_url = link['href'] if link else ""
        user_id = profile_url.split("/")[2] if len(profile_url.split("/")) > 2 else name

        # Extract streets count. Text is like "36656 total streets".
        text = card.get_text(separator=" ")
        streets = 0
        try:
            match = re.search(r'([\d,]+)\s+total streets', text)
            if match:
                streets = int(match.group(1).replace(",", ""))
        except Exception as e:
            _progress_log(f"Error parsing streets for {name}: {e}")

        page_runners.append({
            "name": name,
            "streets": streets,
            "profile_url": profile_url,
            "user_id": user_id,
        })
    return page_runners


def fetch_leaderboard():
    location_cache = load_location_cache()

    # Fetch all leaderboard pages concurrently, preserving page order.
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        pages = list(executor.map(_fetch_leaderboard_page, range(1, PAGES_TO_FETCH + 1)))

    runners = [r for page_runners in pages for r in page_runners]

    # Determine which runners still need a location lookup (cache miss + no flag).
    to_lookup = {}  # user_id -> profile_url
    for r in runners:
        if has_flag(r["name"]):
            continue
        if r["user_id"] in location_cache:
            continue
        to_lookup.setdefault(r["user_id"], r["profile_url"])

    # Fetch the missing locations concurrently.
    cache_updated = False
    if to_lookup:
        def lookup(item):
            user_id, profile_url = item
            _progress_log(f"Fetching location for user {user_id}...")
            location = get_runner_location(profile_url)
            return user_id, country_to_flag(location) if location else ""

        with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            for user_id, flag in executor.map(lookup, to_lookup.items()):
                location_cache[user_id] = flag
                cache_updated = True

    # Apply flags to names now that the cache is fully populated.
    for r in runners:
        if not has_flag(r["name"]):
            flag = location_cache.get(r["user_id"], "")
            if flag:
                r["name"] = f"{r['name']} {flag}"
        r.pop("user_id", None)

    if cache_updated:
        save_location_cache(location_cache)

    return runners[:50] # Return top 50

def load_previous_data():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r") as f:
            return json.load(f)
    return None

def save_data(data):
    with open(DATA_FILE, "w") as f:
        json.dump(data, f, indent=2)
    
    # Also save timestamped version for history
    if not os.path.exists(HISTORY_DIR):
        os.makedirs(HISTORY_DIR)
    
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    history_file = os.path.join(HISTORY_DIR, f"leaderboard_{timestamp}.json")
    with open(history_file, "w") as f:
        json.dump(data, f, indent=2)
    print(f"Saved historical snapshot: {history_file}")

def calculate_deltas(current_runners, previous_data):
    if not previous_data:
        return current_runners
        
    prev_map = {r["name"]: r for r in previous_data["runners"]}
    prev_ranks = {r["name"]: i + 1 for i, r in enumerate(previous_data["runners"])}
    
    for i, runner in enumerate(current_runners):
        name = runner["name"]
        current_rank = i + 1
        
        if name in prev_map:
            prev_runner = prev_map[name]
            prev_rank = prev_ranks.get(name, 999)
            
            runner["streets_delta"] = runner["streets"] - prev_runner["streets"]
            runner["rank_delta"] = prev_rank - current_rank # Positive means gained rank (e.g. 5 -> 3 is +2)
        else:
            runner["streets_delta"] = 0
            runner["rank_delta"] = 0 # New entrant
            
    return current_runners

def load_historical_data():
    """Load all historical data files for time series chart"""
    if not os.path.exists(HISTORY_DIR):
        return []
    
    history_files = sorted([f for f in os.listdir(HISTORY_DIR) if f.startswith("leaderboard_") and f.endswith(".json")])
    historical_data = []
    
    for filename in history_files:
        filepath = os.path.join(HISTORY_DIR, filename)
        with open(filepath, "r") as f:
            data = json.load(f)
            historical_data.append(data)
    
    return historical_data

def get_history_files_for_js():
    if not os.path.exists(HISTORY_DIR):
        return "[]"
    
    files = []
    for f in sorted(os.listdir(HISTORY_DIR)):
        if f.startswith("leaderboard_") and f.endswith(".json"):
            # Parse timestamp from filename: leaderboard_YYYYMMDD_HHMMSS.json
            try:
                timestamp_str = f.replace("leaderboard_", "").replace(".json", "")
                dt = datetime.strptime(timestamp_str, "%Y%m%d_%H%M%S")
                formatted_date = dt.strftime("%Y-%m-%d %H:%M")
                files.append({
                    "file": f"{HISTORY_DIR}/{f}",
                    "date": formatted_date
                })
            except ValueError:
                continue
                
    return json.dumps(files, indent=4)


def fetch_total_runners(city_id, known_rank=0, headers=None):
    """Get total runners for a city (as listed on the city leaderboard).

    The leaderboard pager exposes the total page count (``<input name="page"
    max="N">``), so we read page 1 for that count then jump straight to the last
    page to get its highest rank. That's just two requests regardless of how big
    the city is, instead of scanning every page.
    """
    base = f"https://citystrides.com/users/search?context=city_users-{city_id}"

    resp = SESSION.get(f"{base}&page=1")
    if resp.status_code != 200:
        return known_rank

    html = resp.content.decode("utf-8", "ignore")
    m = re.search(r'max="(\d+)"[^>]*name="page"', html)
    last_page = int(m.group(1)) if m else 1

    if last_page <= 1:
        entries = parse_leaderboard_entries(BeautifulSoup(resp.content, "html.parser"))
        return max((e["rank"] for e in entries), default=known_rank)

    resp = SESSION.get(f"{base}&page={last_page}")
    if resp.status_code != 200:
        return known_rank
    entries = parse_leaderboard_entries(BeautifulSoup(resp.content, "html.parser"))
    return max((e["rank"] for e in entries), default=known_rank)


def parse_leaderboard_entries(soup):
    """Parse all leaderboard entries from a page, including private striders."""
    entries = []

    cards = soup.find_all("div", class_=lambda c: c and "col-span-1" in c)
    for card in cards:
        name_tag = card.find("h3")
        name = name_tag.get_text(strip=True) if name_tag else "?"
        text = card.get_text(separator=" ", strip=True)
        pct_match = re.search(r'([\d.]+)%', text)
        rank_match = re.search(r'(\d+)(?:st|nd|rd|th)\s+Place', text)
        if pct_match and rank_match:
            entries.append({
                "name": name,
                "pct": float(pct_match.group(1)),
                "rank": int(rank_match.group(1)),
            })

    page_text = soup.get_text()
    for m in re.finditer(
        r'private\s+[Ss]trider\s+is\s+in\s+(\d+)(?:st|nd|rd|th)\s+Place\s+at\s+([\d.]+)%',
        page_text,
    ):
        entries.append({
            "name": "A private Strider",
            "pct": float(m.group(2)),
            "rank": int(m.group(1)),
        })

    entries.sort(key=lambda e: e["rank"])
    return entries


def fetch_runner_above(city_id, rank, conor_pct, headers=None):
    """Fetch the runner ranked one above Conor from the city leaderboard"""
    if rank <= 1:
        return None

    page = max(1, (rank - 1) // 12 + 1)

    lb_url = f"https://citystrides.com/users/search?context=city_users-{city_id}&page={page}"
    resp = SESSION.get(lb_url)
    if resp.status_code != 200:
        return None

    soup = BeautifulSoup(resp.content, "html.parser")
    entries = parse_leaderboard_entries(soup)

    conor_idx = None
    for i, entry in enumerate(entries):
        if "Conor" in entry["name"]:
            conor_idx = i
            break

    if conor_idx is None:
        return None
    if conor_idx > 0:
        above = entries[conor_idx - 1]
        if above["pct"] == conor_pct:
            return None
        return {"name": above["name"], "pct": above["pct"]}
    if page > 1:
        prev_url = f"https://citystrides.com/users/search?context=city_users-{city_id}&page={page - 1}"
        prev_resp = SESSION.get(prev_url)
        if prev_resp.status_code == 200:
            prev_entries = parse_leaderboard_entries(
                BeautifulSoup(prev_resp.content, "html.parser")
            )
            if prev_entries:
                above = prev_entries[-1]
                if above["pct"] == conor_pct:
                    return None
                return {"name": above["name"], "pct": above["pct"]}
    return None


def _process_city(city_id, city_name, label):
    """Fetch/parse a single city directly from its city page. Thread-safe.

    We deliberately hit the per-city page (which is fast) instead of scraping
    the user's profile page, which is huge and can take 10s+ to render.
    """
    started = time.monotonic()
    city_path = f"/users/{CONOR_USER_ID}/cities/{city_id}"
    city_full_url = f"https://citystrides.com{city_path}"

    resp = SESSION.get(city_full_url)
    if resp.status_code != 200:
        _progress_advance(f"  Could not fetch {city_name} (id={city_id})")
        return None

    soup = BeautifulSoup(resp.content, "html.parser")
    text = soup.get_text(separator=" ")

    pct_match = re.search(r'([\d.]+)%', text)
    percentage = float(pct_match.group(1)) if pct_match else 0.0

    rank_match = re.search(r'(\d+)(?:st|nd|rd|th)\s+Place', text)
    rank = int(rank_match.group(1)) if rank_match else 0

    total_match = re.search(r'([\d,]+)\s+streets\s+[\d,.]+\s+miles', text)
    total = int(total_match.group(1).replace(",", "")) if total_match else 0

    completed_match = re.search(r'Place\s+(\d[\d,]*)\s+street', text)
    completed = int(completed_match.group(1).replace(",", "")) if completed_match else 0

    total_runners = fetch_total_runners(city_id, rank) if rank > 0 else 0

    badge = soup.find("span", title="Completed this city")
    was_100 = badge is not None

    above = fetch_runner_above(city_id, rank, percentage)

    above_str = f" | above: {above['name']} ({above['pct']}%)" if above else ""
    status = "💯" if was_100 else ""
    elapsed = time.monotonic() - started
    _progress_advance(
        f"  {GREEN}✓{RESET} {city_name}: {percentage}% ({completed}/{total}), "
        f"rank {rank} of {total_runners} {status}{above_str} [{elapsed:.1f}s]"
    )

    return {
        "city_id": city_id,
        "name": city_name,
        "completed": completed,
        "total": total,
        "percentage": percentage,
        "rank": rank,
        "total_runners": total_runners,
        "city_url": city_full_url,
        "was_100": was_100,
        "runner_above": above,
    }


def _fetch_cities(city_map, label, city_filter=None):
    """Fetch a group of cities concurrently, one request per city page."""
    _progress_log(f"Fetching {label} cities data...")

    targets = [
        (city_id, city_name)
        for city_id, city_name in city_map.items()
        if not (city_filter and city_filter.lower() not in city_name.lower())
    ]

    _progress_add(len(targets))
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        results = executor.map(
            lambda t: _process_city(t[0], t[1], label), targets
        )
        cities = [c for c in results if c]

    cities.sort(key=lambda x: x["percentage"], reverse=True)
    _progress_log(f"Fetched {len(cities)} {label} cities")
    return cities


def fetch_gta_cities(city_filter=None):
    """Fetch GTA city data, one direct request per city page (fast)."""
    return _fetch_cities(GTA_CITIES, "GTA", city_filter)


def fetch_extended_cities(city_filter=None):
    """Fetch extended city data, one direct request per city page."""
    return _fetch_cities(EXTENDED_CITIES, "extended", city_filter)


def load_gta_data():
    if os.path.exists(GTA_DATA_FILE):
        with open(GTA_DATA_FILE, "r") as f:
            return json.load(f)
    return {"cities": {}, "last_updated": None}


def save_gta_data(gta_data):
    with open(GTA_DATA_FILE, "w") as f:
        json.dump(gta_data, f, indent=2)


def update_gta_tracking(cities):
    """Save GTA data snapshot and append a record to the long-term history."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    gta_data = {
        "last_updated": now,
        "cities": {city["city_id"]: city for city in cities},
    }
    save_gta_data(gta_data)
    append_gta_history(cities, now)
    return cities


def append_gta_history(cities, now):
    """Append a snapshot of city completion counts to gta_history.json.

    Records are deduped by Toronto's completed count so the completion chart only
    gains a new point when streets are actually completed in Toronto.
    """
    if os.path.exists(GTA_HISTORY_FILE):
        with open(GTA_HISTORY_FILE, "r") as f:
            history = json.load(f)
    else:
        history = {"records": []}

    records = history.setdefault("records", [])

    city_map = {
        c["city_id"]: {"completed": c["completed"], "total": c["total"]}
        for c in cities
    }
    if not city_map:
        return

    new_toronto = city_map.get(TORONTO_CITY_ID, {}).get("completed")
    if records:
        last_toronto_data = records[-1].get("cities", {}).get(TORONTO_CITY_ID, {})
        last_toronto = last_toronto_data.get("completed")
        if new_toronto is not None and new_toronto == last_toronto:
            if last_toronto >= last_toronto_data.get("total", last_toronto + 1):
                # Toronto's completed snapshot is historical now; never move its
                # August 27 endpoint forward during later data refreshes.
                return
            # No change in Toronto completion; refresh the latest record in place
            # (keeps totals current) instead of adding a duplicate point.
            records[-1] = {"date": now, "cities": city_map}
            with open(GTA_HISTORY_FILE, "w") as f:
                json.dump(history, f, indent=2)
            return

    records.append({"date": now, "cities": city_map})
    with open(GTA_HISTORY_FILE, "w") as f:
        json.dump(history, f, indent=2)


def get_toronto_series_for_js():
    """Build Toronto's historical series through its fixed completion date."""
    if not os.path.exists(GTA_HISTORY_FILE):
        return "[]"
    with open(GTA_HISTORY_FILE, "r") as f:
        history = json.load(f)
    series = []
    for rec in history.get("records", []):
        t = rec.get("cities", {}).get(TORONTO_CITY_ID)
        if not t:
            continue
        is_complete = t["completed"] >= t["total"]
        series.append({
            "date": TORONTO_COMPLETION_DATE if is_complete else rec["date"],
            "completed": t["completed"],
            "total": t["total"],
        })
        if is_complete:
            break
    return json.dumps(series, indent=4)


def ordinal(n):
    if 11 <= (n % 100) <= 13:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def find_firefox_profile():
    """Return the default Firefox profile, with an environment override."""
    import configparser
    from pathlib import Path

    override = os.environ.get("CITYSTRIDES_FIREFOX_PROFILE")
    if override:
        profile = Path(override).expanduser()
        if profile.is_dir():
            return profile
        raise RuntimeError(
            f"CITYSTRIDES_FIREFOX_PROFILE is not a directory: {profile}"
        )

    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config").expanduser()
    firefox_roots = (
        config_home / "mozilla/firefox",
        Path.home() / "snap/firefox/common/.mozilla/firefox",
        Path.home() / ".mozilla/firefox",
    )
    for root in firefox_roots:
        profiles_file = root / "profiles.ini"
        if not profiles_file.is_file():
            continue

        profiles = configparser.ConfigParser()
        profiles.read(profiles_file)

        # Firefox's installation-specific default takes precedence over the
        # older Default=1 flag on a Profile section.
        for section in profiles.sections():
            if not section.startswith("Install"):
                continue
            default_path = profiles.get(section, "Default", fallback=None)
            if default_path:
                profile = root / default_path
                if profile.is_dir():
                    return profile

        sections = [s for s in profiles.sections() if s.startswith("Profile")]
        sections.sort(key=lambda s: profiles.getboolean(s, "Default", fallback=False), reverse=True)
        for section in sections:
            configured_path = Path(profiles.get(section, "Path"))
            profile = root / configured_path if profiles.getboolean(
                section, "IsRelative", fallback=True
            ) else configured_path
            if profile.is_dir():
                return profile

    raise RuntimeError(
        "no Firefox profile was found; set CITYSTRIDES_FIREFOX_PROFILE to one"
    )


def update_map_screenshot():
    """Render the signed-in CityStrides LifeMap and atomically save its map area."""
    import shutil
    from pathlib import Path

    try:
        from selenium import webdriver
        from selenium.webdriver.common.by import By
        from selenium.webdriver.firefox.firefox_profile import FirefoxProfile
        from selenium.webdriver.support.ui import WebDriverWait
    except ImportError as exc:
        raise RuntimeError(
            "Selenium is required for --map; run `uv sync` to install it."
        ) from exc

    source_profile = find_firefox_profile()
    firefox_profile = FirefoxProfile(str(source_profile))
    profile_copy_root = Path(firefox_profile.path).parent

    options = webdriver.FirefoxOptions()
    options.add_argument("-headless")
    options.profile = firefox_profile
    snap_firefox = Path("/snap/firefox/current/usr/lib/firefox/firefox")
    if snap_firefox.is_file():
        options.binary_location = str(snap_firefox)

    temp_file = f".{MAP_SCREENSHOT_FILE}.tmp.png"
    driver = None
    print(f"Updating map screenshot from {MAP_URL} using your Firefox session...")
    try:
        driver = webdriver.Firefox(options=options)
        driver.set_window_size(1900, 1320)
        driver.get(MAP_URL)

        wait = WebDriverWait(driver, 45)
        map_element = wait.until(lambda browser: browser.find_element(By.ID, "map"))
        logged_in_user = str(driver.execute_script("return window.loggedInUserId"))
        if logged_in_user != CONOR_USER_ID:
            raise RuntimeError(
                f"Firefox profile {source_profile} is not signed in to CityStrides "
                f"as user {CONOR_USER_ID}; sign in at https://citystrides.com "
                "in Firefox and retry"
            )
        wait.until(
            lambda browser: browser.execute_script(
                """
                const canvas = document.querySelector('#map canvas.mapboxgl-canvas');
                return Boolean(canvas && canvas.width > 0 && canvas.height > 0 &&
                    document.querySelector('#map .mapboxgl-ctrl-attrib'));
                """
            )
        )

        # Size the map itself to the reference capture, independently of the
        # browser chrome dimensions used by a particular Firefox version.
        target_width, target_height = 1845, 1188
        for _ in range(3):
            map_size = map_element.size
            if map_size == {"width": target_width, "height": target_height}:
                break
            window_size = driver.get_window_size()
            driver.set_window_size(
                window_size["width"] + target_width - map_size["width"],
                window_size["height"] + target_height - map_size["height"],
            )
            time.sleep(0.5)

        # The canvas appears before the LifeMap overlay has finished
        # loading, so give Mapbox a short settling window before capture.
        time.sleep(8)
        driver.execute_script(
            "document.querySelector('#map .mapboxgl-control-container').style.display = 'none';"
        )
        if not map_element.screenshot(temp_file):
            raise RuntimeError("the browser did not produce a screenshot")
        if os.path.getsize(temp_file) < 100_000:
            raise RuntimeError("the captured map appears to be blank")

        os.replace(temp_file, MAP_SCREENSHOT_FILE)
        print(f"Updated {MAP_SCREENSHOT_FILE}")
    except Exception as exc:
        raise RuntimeError(f"could not capture {MAP_URL}: {exc}") from exc
    finally:
        if driver is not None:
            try:
                driver.quit()
            except Exception:
                pass
        if os.path.exists(temp_file):
            os.remove(temp_file)
        shutil.rmtree(profile_copy_root, ignore_errors=True)


def generate_html(runners, last_updated, gta_cities=None, extended_cities=None):
    # Generate history files JSON for the frontend
    history_files_json = get_history_files_for_js()
    toronto_series_json = get_toronto_series_for_js()

    if os.path.exists(MAP_SCREENSHOT_FILE):
        map_timestamp = os.path.getmtime(MAP_SCREENSHOT_FILE)
        map_updated = datetime.fromtimestamp(map_timestamp).strftime("%Y-%m-%d %H:%M:%S")
        map_content_html = f"""<p class="updated">Snapshot updated: {map_updated}</p>
            <a href="{MAP_URL}" target="_blank" aria-label="Open the live CityStrides map">
                <img class="map-screenshot" src="{MAP_SCREENSHOT_FILE}?v={int(map_timestamp)}" alt="CityStrides map for Conor Hoekstra">
            </a>"""
    else:
        map_content_html = """<p class="map-placeholder">
                No map snapshot yet. Run <code>uv run update_leaderboard.py --map</code>
                to create one.
            </p>"""

    # Build GTA cities table rows
    gta_rows_html = ""
    if gta_cities:
        for city in gta_cities:
            is_100 = city["percentage"] >= 100.0
            was_100 = city.get("was_100", False)

            row_class = ""
            if is_100:
                row_class = ' class="city-100"'
            elif was_100:
                row_class = ' class="city-was-100"'

            hundred_emoji = "💯" if is_100 or was_100 else ""
            rank_str = f"{ordinal(city['rank'])} of {city['total_runners']:,}" if city['total_runners'] > 0 else ordinal(city['rank'])

            above = city.get("runner_above")
            above_name = above["name"] if above else "-"
            above_pct = f"{above['pct']:.2f}%" if above else ""

            gta_rows_html += f"""
                <tr{row_class}>
                    <td><a href="{city['city_url']}" class="profile-link" target="_blank">{city['name']}</a></td>
                    <td>{city['completed']:,} / {city['total']:,}</td>
                    <td><strong>{city['percentage']:.2f}%</strong></td>
                    <td>{rank_str}</td>
                    <td>{above_name}</td>
                    <td>{above_pct}</td>
                    <td style="text-align:center; font-size:1.2em;">{hundred_emoji}</td>
                </tr>"""

    # Build extended cities table rows
    extended_rows_html = ""
    if extended_cities:
        for city in extended_cities:
            is_100 = city["percentage"] >= 100.0
            was_100 = city.get("was_100", False)

            row_class = ""
            if is_100:
                row_class = ' class="city-100"'
            elif was_100:
                row_class = ' class="city-was-100"'

            hundred_emoji = "💯" if is_100 or was_100 else ""
            rank_str = f"{ordinal(city['rank'])} of {city['total_runners']:,}" if city['total_runners'] > 0 else ordinal(city['rank'])

            above = city.get("runner_above")
            above_name = above["name"] if above else "-"
            above_pct = f"{above['pct']:.2f}%" if above else ""

            extended_rows_html += f"""
                <tr{row_class}>
                    <td><a href="{city['city_url']}" class="profile-link" target="_blank">{city['name']}</a></td>
                    <td>{city['completed']:,} / {city['total']:,}</td>
                    <td><strong>{city['percentage']:.2f}%</strong></td>
                    <td>{rank_str}</td>
                    <td>{above_name}</td>
                    <td>{above_pct}</td>
                    <td style="text-align:center; font-size:1.2em;">{hundred_emoji}</td>
                </tr>"""

    html = f"""
<!DOCTYPE html>
<html lang="en">

<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>CityStrides Rankings</title>
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
    <style>
        body {{
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
            background: #f4f4f5;
            color: #18181b;
            margin: 0;
            padding: 30px;
            font-size: 24px;
        }}

        .main-container {{
            max-width: 1400px;
            margin: 0 auto;
            background: white;
            padding: 30px;
            border-radius: 12px;
            box-shadow: 0 2px 6px rgba(0, 0, 0, 0.1);
        }}

        h1 {{
            text-align: center;
            color: #4c1d95;
            margin-bottom: 10px;
        }}

        .tab-bar {{
            display: flex;
            justify-content: center;
            gap: 0;
            border-bottom: 2px solid #e4e4e7;
            margin-bottom: 0;
        }}

        .tab-btn {{
            display: inline-block;
            padding: 14px 28px;
            background: none;
            border: none;
            border-bottom: 3px solid transparent;
            margin-bottom: -2px;
            font-size: 0.9em;
            font-weight: 500;
            color: #71717a;
            cursor: pointer;
            text-decoration: none;
            transition: all 0.2s;
        }}

        .tab-btn:hover {{
            color: #4c1d95;
            background: #faf5ff;
        }}

        .tab-btn.active {{
            color: #4c1d95;
            border-bottom-color: #4c1d95;
            font-weight: 600;
        }}

        .tab-content {{
            display: none;
            padding-top: 20px;
        }}

        .tab-content.active {{
            display: block;
        }}

        .updated {{
            text-align: center;
            color: #71717a;
            font-size: 0.8em;
            margin-bottom: 20px;
        }}

        .delta-controls {{
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 15px;
            margin-bottom: 30px;
            flex-wrap: wrap;
            padding: 20px;
            background: #f8fafc;
            border-radius: 8px;
        }}

        .delta-controls label {{
            font-size: 0.85em;
            font-weight: 500;
            color: #4c1d95;
        }}

        .delta-controls select {{
            padding: 10px 15px;
            font-size: 0.85em;
            border: 2px solid #e4e4e7;
            border-radius: 6px;
            background: white;
            cursor: pointer;
            min-width: 180px;
        }}

        .delta-controls select:focus {{
            outline: none;
            border-color: #4c1d95;
        }}

        .delta-arrow {{
            font-size: 1.5em;
            color: #4c1d95;
        }}

        table {{
            width: 100%;
            border-collapse: collapse;
            font-size: 1em;
        }}

        th,
        td {{
            padding: 12px 18px;
            text-align: left;
            border-bottom: 1px solid #e4e4e7;
        }}

        th {{
            background: #f8fafc;
            font-weight: 600;
            position: sticky;
            top: 0;
            z-index: 10;
        }}

        th.custom-col {{
            background: #ede9fe;
        }}

        .rank-up {{
            color: #16a34a;
        }}

        .rank-down {{
            color: #dc2626;
        }}

        .streets-up {{
            color: #16a34a;
            font-size: 0.9em;
        }}

        .streets-down {{
            color: #dc2626;
            font-size: 0.9em;
        }}

        .gap {{
            color: #71717a;
            font-size: 0.9em;
        }}

        .profile-link {{
            color: #4c1d95;
            text-decoration: none;
            font-weight: 500;
        }}

        .profile-link:hover {{
            text-decoration: underline;
        }}

        .toggle-button {{
            display: inline-block;
            margin: 0 0 30px 0;
            padding: 12px 24px;
            background: #4c1d95;
            color: white;
            border: none;
            border-radius: 8px;
            font-size: 0.9em;
            cursor: pointer;
            transition: background 0.3s;
        }}

        .toggle-button:hover {{
            background: #5b21b6;
        }}

        .city-100 {{
            background-color: #dcfce7;
        }}

        .city-was-100 {{
            background-color: #fef9c3;
        }}

        .modal {{
            display: none;
            position: fixed;
            z-index: 1000;
            left: 0;
            top: 0;
            width: 100%;
            height: 100%;
            background-color: rgba(0, 0, 0, 0.5);
            backdrop-filter: blur(4px);
        }}

        .modal.visible {{
            display: flex;
            align-items: center;
            justify-content: center;
        }}

        .modal-content {{
            background: white;
            padding: 40px;
            border-radius: 16px;
            width: 90%;
            max-width: 1400px;
            max-height: 90vh;
            overflow-y: auto;
            box-shadow: 0 20px 60px rgba(0, 0, 0, 0.3);
            position: relative;
        }}

        .modal-close {{
            position: absolute;
            top: 20px;
            right: 20px;
            font-size: 32px;
            font-weight: bold;
            color: #71717a;
            cursor: pointer;
            background: none;
            border: none;
            padding: 0;
            width: 40px;
            height: 40px;
            display: flex;
            align-items: center;
            justify-content: center;
            border-radius: 50%;
            transition: all 0.2s;
        }}

        .modal-close:hover {{
            background: #f4f4f5;
            color: #18181b;
        }}

        .time-series-container {{
            position: relative;
            height: 600px;
            width: 100%;
            margin-top: 20px;
        }}

        .completion-chart-container {{
            position: relative;
            height: 450px;
            width: 100%;
            margin-top: 10px;
        }}

        .completion-summary {{
            font-size: 0.85em;
            color: #18181b;
            background: #f8fafc;
            border-left: 4px solid #4c1d95;
            padding: 16px 20px;
            border-radius: 6px;
            margin: 10px 0 0 0;
            line-height: 1.5;
        }}

        .completion-summary strong {{
            color: #4c1d95;
        }}

        .map-screenshot {{
            display: block;
            width: 100%;
            height: auto;
            border: 1px solid #e4e4e7;
            border-radius: 8px;
        }}

        .map-placeholder {{
            padding: 40px 20px;
            color: #71717a;
            background: #f8fafc;
            border: 1px dashed #a1a1aa;
            border-radius: 8px;
            text-align: center;
        }}

        /* Let wide tables scroll horizontally instead of overflowing the viewport */
        .table-scroll {{
            width: 100%;
            overflow-x: auto;
            -webkit-overflow-scrolling: touch;
        }}

        @media (max-width: 768px) {{
            body {{
                padding: 10px;
                font-size: 16px;
            }}

            .main-container {{
                padding: 16px;
                border-radius: 10px;
            }}

            h1 {{
                font-size: 1.5em;
            }}

            /* Horizontal scroll for the tab bar so buttons never wrap awkwardly */
            .tab-bar {{
                justify-content: center;
                overflow-x: auto;
                -webkit-overflow-scrolling: touch;
                scrollbar-width: none;
            }}

            .tab-bar::-webkit-scrollbar {{
                display: none;
            }}

            .tab-btn {{
                flex: 1 1 0;
                padding: 12px 6px;
                font-size: 0.95em;
                white-space: nowrap;
                text-align: center;
            }}

            .tab-content {{
                padding-top: 16px;
            }}

            .delta-controls {{
                flex-direction: column;
                align-items: stretch;
                gap: 8px;
                padding: 14px;
                margin-bottom: 20px;
            }}

            .delta-controls select {{
                min-width: 0;
                width: 100%;
                box-sizing: border-box;
            }}

            .delta-controls .delta-arrow {{
                display: none;
            }}

            .toggle-button {{
                display: block;
                width: 100%;
                box-sizing: border-box;
                margin: 0 0 20px 0;
                padding: 14px 16px;
            }}

            th,
            td {{
                padding: 9px 10px;
                font-size: 0.85em;
            }}

            /* Keep numeric/short columns from wrapping; let names wrap */
            td:first-child,
            th:first-child {{
                white-space: nowrap;
            }}

            .modal-content {{
                padding: 20px 16px;
                width: 94%;
            }}

            .modal-close {{
                top: 10px;
                right: 10px;
            }}

            .time-series-container {{
                height: 60vh;
            }}

            .completion-chart-container {{
                height: 320px;
            }}

            .completion-summary {{
                font-size: 0.9em;
            }}

            h3 {{
                font-size: 1.15em;
            }}
        }}
    </style>
</head>

<body>
    <div class="main-container">
        <h1>CityStrides Rankings</h1>

        <div class="tab-bar" role="tablist" aria-label="Rankings views">
            <a class="tab-btn active" data-tab="leaderboard" href="#leaderboard" role="tab" aria-selected="true" aria-controls="tab-leaderboard">Top 50</a>
            <a class="tab-btn" data-tab="gta" href="#gta" role="tab" aria-selected="false" aria-controls="tab-gta">GTA</a>
            <a class="tab-btn" data-tab="map" href="#map" role="tab" aria-selected="false" aria-controls="tab-map">Map</a>
        </div>

        <div id="tab-leaderboard" class="tab-content active">
            <div style="text-align: center; margin-top: 20px;">
                <button class="toggle-button" onclick="openModal()">📈 View Rank History (Top 30)</button>
            </div>
            <p class="updated">Last updated: {last_updated}</p>

            <div class="delta-controls">
                <label for="fromDate">Custom compare from:</label>
                <select id="fromDate" onchange="updateCustomDeltas()"></select>
                <span class="delta-arrow">→</span>
                <label for="toDate">to:</label>
                <select id="toDate" onchange="updateCustomDeltas()"></select>
            </div>

            <div class="table-scroll">
            <table>
                <thead>
                    <tr>
                        <th>Rank</th>
                        <th>Runner</th>
                        <th>Streets</th>
                        <th>Gap</th>
                        <th>Streets Δ</th>
                        <th>Rank Δ</th>
                        <th class="custom-col">Custom Streets Δ</th>
                        <th class="custom-col">Custom Rank Δ</th>
                    </tr>
                </thead>
                <tbody>
    """
    
    for i, runner in enumerate(runners):
        rank = i + 1
        rank_delta = runner.get("rank_delta", 0)
        streets_delta = runner.get("streets_delta", 0)
        
        # Calculate gap to runner ahead
        gap = 0
        if i > 0:
            gap = runners[i-1]['streets'] - runner['streets']
        
        # Gap display
        gap_display = f"-{gap:,}" if i > 0 else "-"
        
        # Streets delta display
        streets_delta_display = "-"
        streets_delta_class = "streets-up" # Default green, change if negative
        if streets_delta > 0:
            streets_delta_display = f"+{streets_delta}"
        elif streets_delta < 0:
            streets_delta_display = f"{streets_delta}"
            streets_delta_class = "streets-down"
            
        # Rank delta display
        rank_delta_display = "-"
        rank_delta_class = ""
        if rank_delta > 0:
            rank_delta_display = f"▲{rank_delta}"
            rank_delta_class = "rank-up"
        elif rank_delta < 0:
            rank_delta_display = f"▼{abs(rank_delta)}"
            rank_delta_class = "rank-down"
        
        html += f"""
                <tr data-url="{runner['profile_url']}">
                    <td>{rank}</td>
                    <td><a href="https://citystrides.com{runner['profile_url']}" class="profile-link" target="_blank">{runner['name']}</a></td>
                    <td>{runner['streets']:,}</td>
                    <td class="gap">{gap_display}</td>
                    <td class="{streets_delta_class}">{streets_delta_display}</td>
                    <td class="{rank_delta_class}">{rank_delta_display}</td>
                    <td class="custom-streets">-</td>
                    <td class="custom-rank">-</td>
                </tr>
        """
        
    html += f"""
                </tbody>
            </table>
            </div>
        </div>

        <div id="tab-gta" class="tab-content">
            <p class="updated" style="margin-top: 20px;">Data for <a href="https://citystrides.com/users/{CONOR_USER_ID}" class="profile-link" target="_blank">Conor Hoekstra</a> &middot; Last updated: {last_updated}</p>
            <div class="table-scroll">
            <table>
                <thead>
                    <tr>
                        <th>City</th>
                        <th>Progress</th>
                        <th>% Complete</th>
                        <th>Rank</th>
                        <th>Next Target</th>
                        <th>Their %</th>
                        <th style="text-align:center;">💯</th>
                    </tr>
                </thead>
                <tbody>
                    {gta_rows_html}
                </tbody>
            </table>
            </div>

            <h3 style="color: #4c1d95; margin-top: 40px;">Extended</h3>
            <div class="table-scroll">
            <table>
                <thead>
                    <tr>
                        <th>City</th>
                        <th>Progress</th>
                        <th>% Complete</th>
                        <th>Rank</th>
                        <th>Next Target</th>
                        <th>Their %</th>
                        <th style="text-align:center;">💯</th>
                    </tr>
                </thead>
                <tbody>
                    {extended_rows_html}
                </tbody>
            </table>
            </div>

            <h3 style="color: #4c1d95; margin-top: 40px;">Toronto Completion</h3>
            <p id="torontoCompletionSummary" class="completion-summary"></p>
            <div class="completion-chart-container">
                <canvas id="torontoCompletionChart"></canvas>
            </div>
        </div>

        <div id="tab-map" class="tab-content">
            {map_content_html}
        </div>
    </div>

    <div id="chartModal" class="modal">
        <div class="modal-content">
            <button class="modal-close" onclick="closeModal()">×</button>
            <h2 style="text-align: center; color: #4c1d95; margin-bottom: 20px;">Rank Progress Over Time</h2>
            <div class="time-series-container">
                <canvas id="timeSeriesChart"></canvas>
            </div>
        </div>
    </div>

    <script>
        const tabIds = ['leaderboard', 'gta', 'map'];

        function switchTab(tabId) {{
            document.querySelectorAll('.tab-btn').forEach(btn => {{
                const isActive = btn.dataset.tab === tabId;
                btn.classList.toggle('active', isActive);
                btn.setAttribute('aria-selected', String(isActive));
            }});
            document.querySelectorAll('.tab-content').forEach(content => {{
                content.classList.toggle('active', content.id === 'tab-' + tabId);
            }});
            if (tabId === 'gta') renderTorontoCompletionChart();
        }}

        function syncTabFromUrl() {{
            const requestedTab = window.location.hash.slice(1);
            const tabId = tabIds.includes(requestedTab) ? requestedTab : 'leaderboard';
            if (requestedTab !== tabId) history.replaceState(null, '', '#' + tabId);
            switchTab(tabId);
        }}

        window.addEventListener('hashchange', syncTabFromUrl);

        document.addEventListener('keydown', function (event) {{
            if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
            if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;

            const target = event.target;
            if (target.matches('input, select, textarea, button') || target.isContentEditable) return;

            const activeTab = document.querySelector('.tab-btn.active');
            const currentIndex = tabIds.indexOf(activeTab.dataset.tab);
            const direction = event.key === 'ArrowRight' ? 1 : -1;
            const nextIndex = (currentIndex + direction + tabIds.length) % tabIds.length;

            event.preventDefault();
            window.location.hash = tabIds[nextIndex];
        }});

        const historyFiles = {history_files_json};

        const torontoSeries = {toronto_series_json};

        let historyCache = {{}};

        async function init() {{
            const fromSelect = document.getElementById('fromDate');
            const toSelect = document.getElementById('toDate');

            historyFiles.forEach((item, index) => {{
                fromSelect.add(new Option(item.date, item.file));
                toSelect.add(new Option(item.date, item.file));
            }});

            if (historyFiles.length > 0) {{
                fromSelect.selectedIndex = 0;
                toSelect.selectedIndex = historyFiles.length - 1;
            }}

            await updateCustomDeltas();
        }}

        async function loadHistoryData(file) {{
            if (historyCache[file]) return historyCache[file];
            try {{
                const response = await fetch(file);
                if (!response.ok) throw new Error('HTTP ' + response.status);
                const data = await response.json();
                historyCache[file] = data;
                return data;
            }} catch (e) {{
                console.error('Failed to load', file, e);
                return null;
            }}
        }}

        async function updateCustomDeltas() {{
            const fromFile = document.getElementById('fromDate').value;
            const toFile = document.getElementById('toDate').value;

            if (!fromFile || !toFile) return;

            const fromData = await loadHistoryData(fromFile);
            const toData = await loadHistoryData(toFile);

            if (!fromData || !toData) return;

            const fromByUrl = {{}};
            fromData.runners.forEach((runner, idx) => {{
                fromByUrl[runner.profile_url] = {{ ...runner, rank: idx + 1 }};
            }});

            const toByUrl = {{}};
            toData.runners.forEach((runner, idx) => {{
                toByUrl[runner.profile_url] = {{ ...runner, rank: idx + 1 }};
            }});

            document.querySelectorAll('#tab-leaderboard tbody tr').forEach(row => {{
                const url = row.dataset.url;
                const fromRunner = fromByUrl[url];
                const toRunner = toByUrl[url];

                const streetsCell = row.querySelector('.custom-streets');
                const rankCell = row.querySelector('.custom-rank');

                if (fromRunner && toRunner) {{
                    const streetsDelta = toRunner.streets - fromRunner.streets;
                    const rankDelta = fromRunner.rank - toRunner.rank;

                    streetsCell.textContent = streetsDelta === 0 ? '-' : (streetsDelta > 0 ? '+' + streetsDelta.toLocaleString() : streetsDelta.toLocaleString());
                    streetsCell.className = 'custom-streets ' + (streetsDelta > 0 ? 'streets-up' : streetsDelta < 0 ? 'streets-down' : '');

                    rankCell.textContent = rankDelta === 0 ? '-' : (rankDelta > 0 ? '▲' + rankDelta : '▼' + Math.abs(rankDelta));
                    rankCell.className = 'custom-rank ' + (rankDelta > 0 ? 'rank-up' : rankDelta < 0 ? 'rank-down' : '');
                }} else {{
                    streetsCell.textContent = '-';
                    streetsCell.className = 'custom-streets';
                    rankCell.textContent = '-';
                    rankCell.className = 'custom-rank';
                }}
            }});
        }}

        function openModal() {{
            document.getElementById('chartModal').classList.add('visible');
            initTimeSeriesChart();
        }}

        function closeModal() {{
            document.getElementById('chartModal').classList.remove('visible');
        }}

        window.onclick = function (event) {{
            if (event.target === document.getElementById('chartModal')) closeModal();
        }}

        document.addEventListener('keydown', function (event) {{
            if (event.key === 'Escape') closeModal();
        }});

        let timeSeriesChart = null;
        async function initTimeSeriesChart() {{
            if (timeSeriesChart) return;

            const allData = await Promise.all(
                historyFiles.map(async (item) => {{
                    const data = await loadHistoryData(item.file);
                    return {{ date: item.date, data }};
                }})
            );

            if (allData.some(d => !d.data)) return;

            const colors = [
                'rgb(76, 29, 149)', 'rgb(220, 38, 38)', 'rgb(22, 163, 74)', 'rgb(37, 99, 235)',
                'rgb(234, 88, 12)', 'rgb(168, 85, 247)', 'rgb(236, 72, 153)', 'rgb(14, 165, 233)',
                'rgb(132, 204, 22)', 'rgb(251, 146, 60)', 'rgb(59, 130, 246)', 'rgb(239, 68, 68)',
                'rgb(16, 185, 129)', 'rgb(245, 158, 11)', 'rgb(139, 92, 246)', 'rgb(244, 114, 182)',
                'rgb(6, 182, 212)', 'rgb(163, 230, 53)', 'rgb(251, 191, 36)', 'rgb(99, 102, 241)',
                'rgb(248, 113, 113)', 'rgb(52, 211, 153)', 'rgb(167, 139, 250)', 'rgb(251, 113, 133)',
                'rgb(34, 211, 238)', 'rgb(190, 242, 100)', 'rgb(252, 211, 77)', 'rgb(129, 140, 248)',
                'rgb(252, 165, 165)', 'rgb(110, 231, 183)', 'rgb(253, 186, 116)', 'rgb(196, 181, 253)',
                'rgb(253, 164, 175)', 'rgb(103, 232, 249)', 'rgb(217, 249, 157)', 'rgb(254, 240, 138)',
                'rgb(165, 180, 252)', 'rgb(254, 202, 202)', 'rgb(167, 243, 208)', 'rgb(254, 215, 170)',
                'rgb(221, 214, 254)', 'rgb(254, 205, 211)', 'rgb(165, 243, 252)', 'rgb(233, 250, 203)',
                'rgb(254, 249, 195)', 'rgb(199, 210, 254)', 'rgb(254, 226, 226)', 'rgb(209, 250, 229)',
                'rgb(254, 235, 200)', 'rgb(238, 242, 255)'
            ];

            const latestRunners = allData[allData.length - 1].data.runners.slice(0, 30);
            const datasets = latestRunners.map((runner, idx) => {{
                const isConor = runner.name.includes('Conor Hoekstra');
                return {{
                    label: runner.name,
                    data: allData.map(({{ data }}) => {{
                        const rankIndex = data.runners.findIndex(r => r.profile_url === runner.profile_url);
                        return rankIndex >= 0 ? rankIndex + 1 : null;
                    }}),
                    borderColor: isConor ? 'rgb(220, 38, 38)' : colors[idx % colors.length],
                    borderWidth: isConor ? 4 : 1.5,
                    tension: 0.1,
                    fill: false,
                    order: isConor ? 0 : 1
                }};
            }});

            const ctx = document.getElementById('timeSeriesChart').getContext('2d');
            timeSeriesChart = new Chart(ctx, {{
                type: 'line',
                data: {{ labels: allData.map(d => d.date), datasets }},
                options: {{
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: {{ legend: {{ display: false }} }},
                    scales: {{
                        x: {{ ticks: {{ maxRotation: 45, minRotation: 45 }} }},
                        y: {{
                            reverse: true,
                            min: 1,
                            max: 30,
                            ticks: {{ stepSize: 5 }}
                        }}
                    }}
                }}
            }});
        }}

        let torontoCompletionChart = null;

        function renderTorontoCompletionChart() {{
            const summaryEl = document.getElementById('torontoCompletionSummary');
            const canvas = document.getElementById('torontoCompletionChart');
            if (!canvas) return;

            const pts = torontoSeries
                .map(d => ({{ t: new Date(d.date.replace(' ', 'T')).getTime(), completed: d.completed, total: d.total }}))
                .filter(p => !isNaN(p.t))
                .sort((a, b) => a.t - b.t);

            if (torontoCompletionChart) {{
                torontoCompletionChart.destroy();
                torontoCompletionChart = null;
            }}

            if (!pts.length) {{
                summaryEl.textContent = 'Toronto completion history is unavailable.';
                return;
            }}

            const last = pts[pts.length - 1];
            const total = last.total;
            const datasets = [{{
                label: 'Streets completed',
                data: pts.map(p => ({{ x: p.t, y: p.completed }})),
                borderColor: 'rgb(76, 29, 149)',
                backgroundColor: 'rgb(76, 29, 149)',
                borderWidth: 2.5,
                pointRadius: 3,
                tension: 0.1,
                fill: false
            }}, {{
                label: 'Total streets (' + total.toLocaleString() + ')',
                data: [{{ x: pts[0].t, y: total }}, {{ x: last.t, y: total }}],
                borderColor: 'rgba(220, 38, 38, 0.6)',
                borderWidth: 1.5,
                borderDash: [3, 3],
                pointRadius: 0,
                fill: false
            }}];

            summaryEl.innerHTML = 'Toronto is complete! All <strong>' + total.toLocaleString() +
                ' streets</strong> were finished on <strong>August 27, 2026</strong>.';

            const ctx = canvas.getContext('2d');
            torontoCompletionChart = new Chart(ctx, {{
                type: 'line',
                data: {{ datasets }},
                options: {{
                    animation: false,
                    responsive: true,
                    maintainAspectRatio: false,
                    interaction: {{ mode: 'nearest', intersect: false }},
                    plugins: {{
                        legend: {{ display: true, labels: {{ boxWidth: 20, font: {{ size: 13 }} }} }},
                        tooltip: {{
                            callbacks: {{
                                title: (items) => new Date(items[0].parsed.x).toLocaleDateString('en-US', {{ year: 'numeric', month: 'short', day: 'numeric' }}),
                                label: (item) => item.dataset.label + ': ' + Math.round(item.parsed.y).toLocaleString()
                            }}
                        }}
                    }},
                    scales: {{
                        x: {{
                            type: 'linear',
                            ticks: {{
                                maxRotation: 45,
                                minRotation: 45,
                                callback: (value) => new Date(value).toLocaleDateString('en-US', {{ month: 'short', day: 'numeric' }})
                            }}
                        }},
                        y: {{ title: {{ display: true, text: 'Streets completed' }} }}
                    }}
                }}
            }});
        }}

        syncTabFromUrl();
        init();
    </script>
</body>
</html>
"""
    
    with open(HTML_FILE, "w") as f:
        f.write(html)
    print(f"Generated {HTML_FILE}")

def serve_site(port):
    """Serve the current directory over HTTP (blocking) so index.html can be
    viewed in a browser. Mirrors `python -m http.server <port>`."""
    import http.server
    import socketserver

    socketserver.TCPServer.allow_reuse_address = True
    try:
        with socketserver.TCPServer(("", port), http.server.SimpleHTTPRequestHandler) as httpd:
            print(f"\nServing HTTP on 0.0.0.0 port {port} (http://0.0.0.0:{port}/)")
            print("Press Ctrl+C to stop.")
            httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped server.")
    except OSError as e:
        print(f"Could not start server on port {port}: {e}")


def main():
    # Parse flags out of argv, leaving any positional arg as the city filter.
    serve = True
    capture_map = False
    port = SERVE_PORT
    positional = []
    args = sys.argv[1:]
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("--no-serve", "-n"):
            serve = False
        elif arg == "--map":
            capture_map = True
        elif arg in ("--port", "-p"):
            i += 1
            port = int(args[i])
        elif arg.startswith("--port="):
            port = int(arg.split("=", 1)[1])
        else:
            positional.append(arg)
        i += 1

    city_filter = positional[0] if positional else None

    if capture_map:
        try:
            update_map_screenshot()
        except RuntimeError as exc:
            print(f"Map screenshot update failed: {exc}", file=sys.stderr)
            return 1

    if city_filter:
        print(f"Filtering cities matching: '{city_filter}'")
        _progress_reset()
        gta_cities = fetch_gta_cities(city_filter)
        extended_cities = fetch_extended_cities(city_filter)
        _progress_finish()
        for city in gta_cities + extended_cities:
            above = city.get("runner_above")
            above_str = f" | above: {above['name']} ({above['pct']}%)" if above else ""
            print(f"  {city['name']}: {city['percentage']}% ({city['completed']}/{city['total']}), rank {city['rank']} of {city['total_runners']}{above_str}")
        return

    print("Starting leaderboard update...")
    overall_start = time.monotonic()

    previous_data = load_previous_data()

    # The three scraping phases are independent, so run them concurrently.
    _progress_reset()
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
        leaderboard_future = executor.submit(fetch_leaderboard)
        gta_future = executor.submit(fetch_gta_cities)
        extended_future = executor.submit(fetch_extended_cities)

        current_runners = leaderboard_future.result()
        gta_cities = gta_future.result()
        extended_cities = extended_future.result()
    _progress_finish()

    print(f"Fetched {len(current_runners)} runners")

    processed_runners = calculate_deltas(current_runners, previous_data)
    
    new_data = {
        "last_updated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "runners": processed_runners
    }
    save_data(new_data)
    
    if gta_cities:
        gta_cities = update_gta_tracking(gta_cities)

    generate_html(processed_runners, new_data["last_updated"], gta_cities, extended_cities)
    print(f"Done in {time.monotonic() - overall_start:.1f}s")

    if serve:
        serve_site(port)

if __name__ == "__main__":
    sys.exit(main())
