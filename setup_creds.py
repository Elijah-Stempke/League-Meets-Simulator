"""
Setup athletic.net credentials for the scraper.

Run this script whenever your credentials expire:
    python setup_creds.py

You need:
  1. Your browser cookie string from DevTools:
     - Open athletic.net in Chrome/Brave
     - F12 -> Network tab -> click any XHR request to athletic.net
     - Under "Request Headers", copy the full value of the "cookie:" header

  2. (Optional) The anet-site-roles-token header value from the same request.
     The script will try to fetch it automatically from your cookies first.
     The token is valid for 7 days.
"""

import json
import sys
import uuid
import base64
import time
from pathlib import Path

try:
    import requests
except ImportError:
    print("ERROR: 'requests' is not installed. Run: pip install requests")
    sys.exit(1)

CREDS_FILE = Path(__file__).parent / "anet_creds.json"

KNOWN_TOKEN_ENDPOINTS = [
    "/api/v1/Auth/GetUserSiteRolesToken",
    "/api/v1/User/GetSiteRolesToken",
    "/api/v1/auth/site-roles-token",
]


def parse_cookie_str(cookie_str):
    cookies = {}
    for part in cookie_str.split(";"):
        part = part.strip()
        if "=" in part:
            k, v = part.split("=", 1)
            cookies[k.strip()] = v.strip()
    return cookies


def try_fetch_token(cookie_str):
    """Try known endpoints to auto-retrieve the anet-site-roles-token."""
    cookie_dict = parse_cookie_str(cookie_str)
    base_headers = {
        "accept": "application/json, text/plain, */*",
        "accept-language": "en-US,en;q=0.9",
        "anet-appinfo": "web:web:0:420",
        "pageguid": str(uuid.uuid4()),
        "priority": "u=1, i",
        "referer": "https://www.athletic.net/",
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
    for path in KNOWN_TOKEN_ENDPOINTS:
        try:
            resp = requests.get(
                f"https://www.athletic.net{path}",
                headers=base_headers,
                cookies=cookie_dict,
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


def decode_token_exp(token):
    try:
        payload_b64 = token.split(".")[1]
        payload_b64 += "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.b64decode(payload_b64))
        return payload.get("exp")
    except Exception:
        return None


def main():
    print("=" * 60)
    print(" Athletic.net Credentials Setup")
    print("=" * 60)
    print()
    print("Step 1: Open athletic.net in your browser.")
    print("Step 2: Press F12 -> Network tab -> filter by Fetch/XHR.")
    print("Step 3: Click any request to www.athletic.net.")
    print("Step 4: Under 'Request Headers', copy the full 'cookie' value.")
    print()
    print("Paste cookie string (single line, press Enter when done):")
    cookie_str = input().strip()
    if not cookie_str:
        print("ERROR: No cookie string provided.")
        sys.exit(1)

    print()
    print("Trying to auto-fetch your session token from athletic.net...")
    token = try_fetch_token(cookie_str)

    if token:
        exp = decode_token_exp(token)
        if exp:
            from datetime import datetime, timezone
            exp_str = datetime.fromtimestamp(exp, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            print(f"Token fetched automatically. Expires: {exp_str}")
        else:
            print("Token fetched automatically.")
    else:
        print("Could not auto-fetch token. You need to provide it manually.")
        print()
        print("In DevTools, find the 'anet-site-roles-token' request header")
        print("from any XHR request to athletic.net and paste it below:")
        print()
        token = input("Paste token: ").strip()
        if not token:
            print("ERROR: No token provided.")
            sys.exit(1)
        exp = decode_token_exp(token)
        if exp and time.time() > exp:
            print("WARNING: This token appears to already be expired.")

    creds = {"token": token, "cookies": cookie_str}
    CREDS_FILE.write_text(json.dumps(creds, indent=2))
    print()
    print(f"Credentials saved to {CREDS_FILE.name}")
    print("You're ready to scrape.")


if __name__ == "__main__":
    main()
