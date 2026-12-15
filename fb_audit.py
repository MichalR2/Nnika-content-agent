"""Denná kontrola už zverejneného obsahu na FB stránke Niky.

Načíta príspevky a Reels stránky, ktoré ešte neboli skontrolované, každý prejde
content_check a výsledok ide do Telegramu. Zachytí aj to, čo Michal zabudol
skontrolovať pred zverejnením (/kontrola).

ID stránky a token sa berú z ../credentials.env (FB_PAGE_ID, FB_PAGE_TOKEN) — tie
isté, ktoré používajú skripty Niky. Nič sa na FB nemení, len číta.
Prvý beh berie len posledné PRVY_BEH_DNI dní, staršie posty preskočí.

CLI (číta FB, volá Claude API, vypíše report; stav uloží len s --uloz):
    ./.venv/bin/python3 fb_audit.py
    ./.venv/bin/python3 fb_audit.py --uloz
"""
import argparse
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import dotenv_values

import content_check

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
CREDENTIALS = BASE_DIR.parent / "credentials.env"
STATE_PATH = BASE_DIR / "fb_audit_state.json"
GRAPH = "https://graph.facebook.com/v25.0"
TIMEOUT_S = 15
PRVY_BEH_DNI = 3
MAX_NA_BEH = 10          # poistka: viac nových postov za deň nečakáme
# UTM, ktoré k odkazu na článok pridáva server Niky pri nahratí Reelu (meranie
# návštev). Muse ho nepíše a pravidlá ho neporušuje — pred kontrolou sa odstráni.
UTM_RE = re.compile(r"(https://chytranika\.sk/clanok/[a-z0-9-]+)\?utm_[^\s]*")


def _bez_utm(text: str) -> str:
    return UTM_RE.sub(r"\1", text)


def _settings() -> tuple[str, str] | None:
    values = dotenv_values(CREDENTIALS)
    page_id = (values.get("FB_PAGE_ID") or "").strip()
    token = (values.get("FB_PAGE_TOKEN") or "").strip()
    if not page_id or not token or page_id.startswith("DOPLN") or token.startswith("DOPLN"):
        return None
    return page_id, token


def _get(path: str, token: str, **params) -> dict:
    params["access_token"] = token
    url = f"{GRAPH}/{path}?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT_S) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        try:
            message = json.load(e).get("error", {}).get("message")
        except ValueError:
            message = None
        # token sa do chyby nedostane: hlásime len správu z Graph API alebo kód
        raise RuntimeError(f"Graph API: {message or f'HTTP {e.code}'}") from None


def _load_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"checked": [], "last_run": None}


def _save_state(state: dict) -> None:
    state["checked"] = state["checked"][-500:]
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def fetch_new(page_id: str, token: str, state: dict) -> list[dict]:
    """Nové položky [{id, kind, text, created, link}] od posledného behu, najstaršie prvé."""
    since_dt = (datetime.fromisoformat(state["last_run"]) - timedelta(days=1)
                if state.get("last_run")
                else datetime.now(timezone.utc) - timedelta(days=PRVY_BEH_DNI))
    since = int(since_dt.timestamp())
    checked = set(state["checked"])
    items = []

    posts = _get(f"{page_id}/posts", token, since=since, limit=25,
                 fields="id,message,created_time,permalink_url")
    for p in posts.get("data", []):
        if p["id"] in checked or not (p.get("message") or "").strip():
            continue
        items.append({"id": p["id"], "kind": "post", "text": p["message"],
                      "created": p["created_time"], "link": p.get("permalink_url", "")})

    reels = _get(f"{page_id}/video_reels", token, limit=25,
                 fields="id,description,created_time,published,post_id")
    podla_post_id = {i["id"].split("_")[-1]: i for i in items}
    for r in reels.get("data", []):
        if r.get("post_id") and r["post_id"] in podla_post_id:
            # Reel sa objaví aj medzi príspevkami — kontrolovať podľa pravidiel Reelu
            podla_post_id[r["post_id"]]["kind"] = "reel"
            continue
        rid = f"reel_{r['id']}"
        created = datetime.fromisoformat(r["created_time"].replace("+0000", "+00:00"))
        if (rid in checked or r.get("published") is False or created < since_dt
                or not (r.get("description") or "").strip()):
            continue
        items.append({"id": rid, "kind": "reel", "text": r["description"],
                      "created": r["created_time"],
                      "link": f"https://www.facebook.com/reel/{r['id']}"})

    for item in items:
        item["text"] = _bez_utm(item["text"])
    items.sort(key=lambda i: i["created"])
    return items[:MAX_NA_BEH]


def run(save: bool = True) -> str | None:
    """Skontroluje nové položky. Vráti text do Telegramu, alebo None, ak nie je čo hlásiť."""
    settings = _settings()
    if settings is None:
        return "⚠️ Denná kontrola FB: chýba FB_PAGE_ID / FB_PAGE_TOKEN v credentials.env."
    page_id, token = settings
    state = _load_state()
    started = datetime.now(timezone.utc).isoformat()
    try:
        items = fetch_new(page_id, token, state)
    except Exception as exc:
        logger.exception("Načítanie FB postov zlyhalo")
        return f"⚠️ Denná kontrola FB: načítanie stránky zlyhalo ({exc})."

    reports, ok_count = [], 0
    for item in items:
        result = content_check.check(item["text"], kind=item["kind"], source="fb_audit",
                                     extra={"fb_id": item["id"]})
        if not result.ok:
            # neúspešnú kontrolu neoznačíme ako hotovú, skúsi sa zajtra znova
            reports.append(content_check.format_report(result, title=f"🔗 {item['link']}"))
            continue
        state["checked"].append(item["id"])
        if result.data["verdikt"] == "ok" and not result.data["problemy"]:
            ok_count += 1
            continue
        title = f"{'🎬 Reel' if item['kind'] == 'reel' else '📝 Príspevok'} {item['created'][:10]}\n🔗 {item['link']}"
        reports.append(content_check.format_report(result, title=title))

    state["last_run"] = started
    if save:
        _save_state(state)
    if not items:
        return None
    head = f"🔎 Denná kontrola FB stránky Niky: {len(items)} nových"
    if ok_count:
        head += f", z toho {ok_count} bez výhrad ✅"
    return "\n\n".join([head, *reports])


def main() -> None:
    parser = argparse.ArgumentParser(description="Denná kontrola zverejneného obsahu Niky.")
    parser.add_argument("--uloz", action="store_true", help="uloží stav (inak len skúška)")
    args = parser.parse_args()
    print(run(save=args.uloz) or "Nič nové na kontrolu.")


if __name__ == "__main__":
    main()
