#!/usr/bin/env python3
"""WoW Token (US) price alert -> phone push via ntfy.sh.

Env (secrets):   BLIZZARD_CLIENT_ID, BLIZZARD_CLIENT_SECRET, NTFY_TOPIC
Env (optional):  LOW_THRESHOLD   alert when price <= this (gold), e.g. 250000
                 HIGH_THRESHOLD  alert when price >= this (gold), e.g. 400000
                 HYSTERESIS_PCT  re-arm only after price moves back this % past threshold (default 1)
                 NTFY_SERVER     default https://ntfy.sh
                 STATE_FILE      default state/token_state.json

Usage:  python3 token_alert.py          # check price, alert on threshold cross
        python3 token_alert.py --test   # send current price as a test push
Stdlib only, no pip install needed.
"""
import base64
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

OAUTH_URL = "https://oauth.battle.net/token"
PRICE_URL = "https://us.api.blizzard.com/data/wow/token/index?namespace=dynamic-us&locale=en_US"
STATE_FILE = Path(os.environ.get("STATE_FILE", "state/token_state.json"))


def _request(req: urllib.request.Request) -> dict:
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def get_access_token(client_id: str, client_secret: str) -> str:
    auth = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    req = urllib.request.Request(
        OAUTH_URL,
        data=urllib.parse.urlencode({"grant_type": "client_credentials"}).encode(),
        headers={"Authorization": f"Basic {auth}"},
    )
    return _request(req)["access_token"]


def get_price(access_token: str) -> tuple[int, str]:
    """Returns (price in gold, last-updated UTC string). API returns copper."""
    req = urllib.request.Request(PRICE_URL, headers={"Authorization": f"Bearer {access_token}"})
    data = _request(req)
    gold = int(data["price"]) // 10_000
    updated = datetime.fromtimestamp(data["last_updated_timestamp"] / 1000, tz=timezone.utc)
    return gold, updated.strftime("%Y-%m-%d %H:%M UTC")


def notify(topic: str, title: str, message: str, priority: str = "high", tags: str = "coin") -> None:
    server = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
    req = urllib.request.Request(
        f"{server}/{topic}",
        data=message.encode(),
        headers={"Title": title, "Priority": priority, "Tags": tags,
                 "Click": "https://wowtoken.app/"},
    )
    urllib.request.urlopen(req, timeout=20).close()


def evaluate(price: int, low: int | None, high: int | None, state: dict, hyst_pct: float = 1.0):
    """Pure logic. Returns (list of (title, msg, tags)), new_state.
    Fires once when price enters a zone; re-arms only after it leaves by hyst_pct."""
    state = {"below": bool(state.get("below")), "above": bool(state.get("above"))}
    alerts = []
    h = hyst_pct / 100

    if low is not None:
        if price <= low and not state["below"]:
            alerts.append((f"WoW Token US: {price:,}g", f"At or below your {low:,}g target.", "chart_with_downwards_trend"))
            state["below"] = True
        elif price > low * (1 + h):
            state["below"] = False

    if high is not None:
        if price >= high and not state["above"]:
            alerts.append((f"WoW Token US: {price:,}g", f"At or above your {high:,}g target.", "chart_with_upwards_trend"))
            state["above"] = True
        elif price < high * (1 - h):
            state["above"] = False

    return alerts, state


def _int_env(name: str) -> int | None:
    v = os.environ.get(name, "").replace(",", "").strip()
    return int(v) if v else None


def main() -> int:
    cid, secret = os.environ.get("BLIZZARD_CLIENT_ID"), os.environ.get("BLIZZARD_CLIENT_SECRET")
    topic = os.environ.get("NTFY_TOPIC")
    if not (cid and secret and topic):
        print("Missing BLIZZARD_CLIENT_ID / BLIZZARD_CLIENT_SECRET / NTFY_TOPIC", file=sys.stderr)
        return 2

    price, updated = get_price(get_access_token(cid, secret))
    print(f"US token price: {price:,}g (updated {updated})")

    if "--test" in sys.argv:
        notify(topic, f"WoW Token US: {price:,}g", f"Test alert. Updated {updated}.", "default", "white_check_mark")
        print("Test notification sent.")
        return 0

    low, high = _int_env("LOW_THRESHOLD"), _int_env("HIGH_THRESHOLD")
    if low is None and high is None:
        print("No LOW_THRESHOLD or HIGH_THRESHOLD set; nothing to alert on.", file=sys.stderr)

    state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    alerts, new_state = evaluate(price, low, high, state, float(os.environ.get("HYSTERESIS_PCT") or 1))

    for title, msg, tags in alerts:
        notify(topic, title, f"{msg} Updated {updated}.", "high", tags)
        print(f"ALERT sent: {title} - {msg}")

    new_state.update(last_price=price, last_checked=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(new_state, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
