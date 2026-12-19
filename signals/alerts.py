"""Turn a change in the book into an alert you can act on.

    python -m signals.alerts            # diff vs the committed signals.json, then send

Run AFTER signals.live has written the new data/reports/signals.json. The
previous state is the version committed in git (HEAD), so a run that finds
nothing new sends nothing, and the alert history is the git history.

Events, per coin and strategy:
  ENTER   FLAT -> LONG/SHORT        place the entry + a stop-market order
  EXIT    LONG/SHORT -> FLAT        close; says whether the stop or the signal did it
  FLIP    LONG <-> SHORT            close and reverse
  STOP    trailing stop moved by >= STOP_MOVE_MIN of price: move your stop order

Delivery (each optional except the log; configure in the repo's settings):
  * data/reports/events.jsonl       always; the dashboard reads it
  * GitHub issue comment            when GITHUB_TOKEN + GITHUB_REPOSITORY are set
                                    (the Action provides both); GitHub then
                                    notifies you by email / mobile app
  * ntfy.sh push                    repo SECRET NTFY_TOPIC (no account needed)
  * Telegram                        secrets TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID
"""

import json
import os
import subprocess
import sys

import requests

from pipeline import config

SIGNALS = config.REPORTS / "signals.json"
EVENTS = config.REPORTS / "events.jsonl"
STOP_MOVE_MIN = 0.005          # 0.5% of price: smaller trail moves are not worth a ping
ISSUE_TITLE = "Marriot signal alerts"


def _px(p):
    return f"{p:,.0f}" if p >= 1000 else f"{p:,.2f}"


def previous_state(path=SIGNALS):
    """signals.json as last committed, or None on the first run."""
    try:
        rel = path.relative_to(config.ROOT).as_posix()
        out = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=config.ROOT,
                             capture_output=True, text=True, check=True).stdout
        return json.loads(out)
    except (subprocess.CalledProcessError, json.JSONDecodeError, FileNotFoundError, ValueError):
        return None


def diff(old, new):
    """List of event dicts describing what changed between two signal states."""
    events = []
    if not old:
        return events
    risk = new.get("risk", 0.005)
    for sym, coin in new["coins"].items():
        before = old.get("coins", {}).get(sym, {}).get("sleeves", {})
        price = coin["price"]
        for fam, s in coin["sleeves"].items():
            b = before.get(fam, {"state": "FLAT"})
            base = {"time": new["as_of"], "symbol": sym, "strategy": fam, "label": s["label"],
                    "price": price}
            was, now = b["state"], s["state"]
            if was == now == "FLAT":
                continue
            if was != now:
                if was == "FLAT":
                    kind = "ENTER"
                elif now == "FLAT":
                    kind = "EXIT"
                else:
                    kind = "FLIP"
                ev = dict(base, kind=kind, side=now if now != "FLAT" else was)
                if now != "FLAT":
                    lev = risk / s["stop_dist_pct"] if s["stop_dist_pct"] > 0 else 0
                    ev.update(entry_price=s["entry_price"], stop=s["stop"],
                              stop_dist_pct=s["stop_dist_pct"], leverage_at_risk=lev)
                if was != "FLAT":
                    last = next((t for t in new.get("recent_trades", [])
                                 if t["symbol"] == sym and t["strategy"] == fam), None)
                    if last:
                        ev.update(exit_price=last["exit_price"], exit_reason=last["reason"],
                                  result_r=last["r"])
                events.append(ev)
            elif now != "FLAT" and b.get("stop") is not None:
                moved = abs(s["stop"] - b["stop"]) / price
                if moved >= STOP_MOVE_MIN:
                    events.append(dict(base, kind="STOP", side=now, old_stop=b["stop"],
                                       stop=s["stop"], stop_dist_pct=s["stop_dist_pct"]))
    return events


def describe(ev):
    coin = ev["symbol"].replace("USDT", "")
    who = f"{coin} · {ev['label']}"
    if ev["kind"] in ("ENTER", "FLIP"):
        head = "FLIP to" if ev["kind"] == "FLIP" else "ENTER"
        return (f"{head} {ev['side']} — {who}\n"
                f"  price ~{_px(ev['price'])}, stop-market at {_px(ev['stop'])} "
                f"({ev['stop_dist_pct']:.1%} away)\n"
                f"  size: notional = account × risk ÷ {ev['stop_dist_pct']:.1%} "
                f"(= {ev['leverage_at_risk']:.2f}x of account at the default risk)")
    if ev["kind"] == "EXIT":
        tail = ""
        if "exit_price" in ev:
            tail = (f"\n  exited at {_px(ev['exit_price'])} by {ev['exit_reason']}, "
                    f"{ev['result_r']:+.2f}R")
        return f"EXIT {ev['side']} — {who}{tail}"
    return (f"MOVE STOP — {who} ({ev['side']})\n"
            f"  {_px(ev['old_stop'])} -> {_px(ev['stop'])} ({ev['stop_dist_pct']:.1%} from price)")


def message(events, new):
    order = {"FLIP": 0, "ENTER": 1, "EXIT": 2, "STOP": 3}
    body = "\n\n".join(describe(e) for e in sorted(events, key=lambda e: order[e["kind"]]))
    book = " · ".join(f"{s.replace('USDT', '')} {c['bias']} ({c['net_leverage']:+.2f}x)"
                      for s, c in new["coins"].items())
    return (f"Marriot · {new['as_of'][:16].replace('T', ' ')} UTC\n\n{body}\n\nBook now: {book}")


# ---------------------------------------------------------------------------
# Delivery
# ---------------------------------------------------------------------------

def _github(text):
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        return "skipped (no GITHUB_TOKEN)"
    api = f"https://api.github.com/repos/{repo}"
    h = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    # Found by title, not label: labels can be dropped, and a lookup that misses
    # would open a fresh issue for every alert.
    issues = requests.get(f"{api}/issues", headers=h, timeout=20,
                          params={"state": "open", "per_page": 100}).json()
    match = [i for i in issues if i.get("title") == ISSUE_TITLE and "pull_request" not in i] \
        if isinstance(issues, list) else []
    if match:
        number = match[0]["number"]
    else:
        owner = repo.split("/")[0]
        created = requests.post(f"{api}/issues", headers=h, timeout=20, json={
            "title": ISSUE_TITLE, "labels": ["signal-alerts"],
            "body": (f"@{owner} every change in the Marriot book is posted here as a comment, "
                     "so GitHub notifies you (email / GitHub mobile app). Keep this issue open; "
                     "unsubscribe from it to mute alerts.")})
        created.raise_for_status()
        number = created.json()["number"]
    r = requests.post(f"{api}/issues/{number}/comments", headers=h, timeout=20,
                      json={"body": "```\n" + text + "\n```"})
    r.raise_for_status()
    return f"issue #{number}"


def ntfy_title(events):
    """Lock-screen headline: what to do, per coin, most urgent first."""
    if not events:
        return "Marriot test alert"
    order = {"FLIP": 0, "ENTER": 1, "EXIT": 2, "STOP": 3}
    words = {"FLIP": "FLIP to", "ENTER": "ENTER", "EXIT": "EXIT", "STOP": "move stop"}
    parts = []
    for e in sorted(events, key=lambda e: order[e["kind"]]):
        part = f"{e['symbol'].replace('USDT', '')} {words[e['kind']]}"
        part += f" {e['side']}" if e["kind"] != "STOP" else ""
        if part not in parts:
            parts.append(part)
    return " · ".join(parts[:3]) + (f" +{len(parts) - 3}" if len(parts) > 3 else "")


def _ntfy(text, events):
    """Push via ntfy.sh. NTFY_TOPIC must be secret: whoever knows it can read it.

    Priority: high (phone buzzes) for anything that needs an order placed or
    closed; low (silent) for stop moves; default for the test message. The
    notification opens the dashboard when tapped.
    """
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        return "skipped (no NTFY_TOPIC)"
    kinds = {e["kind"] for e in events}
    priority = "high" if kinds & {"ENTER", "EXIT", "FLIP"} else "low" if kinds else "default"
    headers = {"Title": ntfy_title(events), "Priority": priority, "Tags": "chart_with_upwards_trend"}
    repo = os.environ.get("GITHUB_REPOSITORY")
    if repo and "/" in repo:
        owner, name = repo.split("/", 1)
        headers["Click"] = f"https://{owner.lower()}.github.io/{name}/"
    server = os.environ.get("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
    r = requests.post(f"{server}/{topic}", data=text.encode(), timeout=20, headers=headers)
    r.raise_for_status()
    return f"ntfy sent ({priority} priority)"     # never print the topic: the logs are public


def _telegram(text):
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return "skipped (no Telegram secrets)"
    r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=20,
                      json={"chat_id": chat, "text": text})
    r.raise_for_status()
    return "telegram sent"


def send_all(text, events):
    failures = 0
    for name, send in (("github", lambda: _github(text)), ("ntfy", lambda: _ntfy(text, events)),
                       ("telegram", lambda: _telegram(text))):
        try:
            print(f"  {name}: {send()}")
        except Exception as exc:                      # noqa: BLE001 -- one channel must not stop others
            failures += 1
            print(f"  {name}: FAILED {exc}")
    return failures


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    new = json.loads(SIGNALS.read_text())
    if "--test" in argv:
        book = " · ".join(f"{s.replace('USDT', '')} {c['bias']} ({c['net_leverage']:+.2f}x)"
                          for s, c in new["coins"].items())
        text = (f"Marriot · TEST ALERT\n\nIf you can read this, this channel works. Real alerts "
                f"look like the README example.\n\nBook now: {book}")
        print(text)
        sys.exit(1 if send_all(text, []) else 0)
    old = previous_state()
    events = diff(old, new)
    if old is None:
        print("no committed previous state: first run, nothing to compare")
        return
    if not events:
        print("no changes in the book")
        return
    with EVENTS.open("a") as f:
        for e in events:
            f.write(json.dumps(e, default=float) + "\n")
    text = message(events, new)
    print(text)
    if send_all(text, events):
        sys.exit(1)                                   # loud, but after every channel was tried


if __name__ == "__main__":
    main()
