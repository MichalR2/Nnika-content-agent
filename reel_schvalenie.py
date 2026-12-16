"""Schvaľovanie Reelov od Muse v Telegrame (video + tlačidlá Zverejniť / Zamietnuť).

Pracovník Niky (scripts/muse_reel_worker.py) po vyrenderovaní zapíše
../data/muse_reely/schvalit/<check_id>.json. Bot ho každých 30 s vyzdvihne, pošle
Michalovi video s tlačidlami a súbor presunie do schvalit/odoslane/.
Po ťuknutí zapíše ../data/muse_reely/fronta/rozhod_<check_id>.json -> systemd
nika-muse-reel.path spustí pracovníka, ktorý Reel zverejní (s označením AI) alebo
zamietne. Bot sám na FB nič nerobí.
"""
import json
import os
import re
from pathlib import Path

NIKA = Path(__file__).resolve().parent.parent
ADRESAR = NIKA / "data" / "muse_reely"
SCHVALIT = ADRESAR / "schvalit"
ODOSLANE = SCHVALIT / "odoslane"
FRONTA = ADRESAR / "fronta"
VIDEA = NIKA / "static" / "reels"
ID_RE = re.compile(r"[0-9a-f]{32}")
ROZHODNUTIA = {"ok": "zverejnit", "no": "zamietnut"}
MAX_VIDEO_B = 49 * 1024 * 1024      # Telegram Bot API berie do 50 MB


def caka_na_odoslanie() -> list[tuple[Path, dict]]:
    """Platné podklady na odoslanie; neplatné presunie bokom, nech sa neopakujú."""
    vysledok = []
    for subor in sorted(SCHVALIT.glob("*.json")):
        data = _platne(subor)
        if data is None:
            oznac_odoslane(subor)
        else:
            vysledok.append((subor, data))
    return vysledok


def _platne(subor: Path) -> dict | None:
    try:
        data = json.loads(subor.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not ID_RE.fullmatch(str(data.get("check_id"))):
        return None
    video = Path(str(data.get("video", ""))).resolve()
    if video.parent != VIDEA.resolve() or video.suffix != ".mp4" or not video.is_file() \
            or video.stat().st_size > MAX_VIDEO_B:
        return None
    data["video"] = video
    return data


def popis_spravy(data: dict) -> str:
    dlzka = data.get("duration_seconds") or 0
    upozornenie = "" if dlzka <= 25 else f"\n⏱ Má {dlzka:.0f} s (odporúčané do 25 s)."
    clanok = data.get("article_url") or "bez článku"
    text = (f"🎬 Reel od Muse na schválenie ({dlzka:.0f} s){upozornenie}\n"
            f"Článok: {clanok}\n\nPopis pod Reelom:\n{data.get('popis', '')}")
    return text[:1000]       # caption má limit 1024 znakov


def oznac_odoslane(subor: Path) -> None:
    ODOSLANE.mkdir(parents=True, exist_ok=True)
    os.replace(subor, ODOSLANE / subor.name)


def zapis_rozhodnutie(check_id: str, akcia: str) -> str | None:
    """Zapíše rozhodnutie pre pracovníka. Vráti 'zverejnit'/'zamietnut' alebo None."""
    rozhodnutie = ROZHODNUTIA.get(akcia)
    if rozhodnutie is None or not ID_RE.fullmatch(check_id):
        return None
    FRONTA.mkdir(parents=True, exist_ok=True)
    docasny = FRONTA / f".rozhod_{check_id}.tmp"
    docasny.write_text(json.dumps({"check_id": check_id, "rozhodnutie": rozhodnutie}),
                       encoding="utf-8")
    os.replace(docasny, FRONTA / f"rozhod_{check_id}.json")
    return rozhodnutie
