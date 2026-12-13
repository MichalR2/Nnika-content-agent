"""Kontrola obsahu pre FB stránku Niky (návrhy z Meta Muse AI aj zverejnené posty).

Text sa posúdi podľa pravidiel v ../PRAVIDLA_OBSAHU_Muse.md (jediný zdroj pravidiel —
čo pošleme Muse, tým sa riadi aj kontrola) a voči článku zo znalostnej bázy, ku
ktorému text patrí. Článok sa určí z odkazu chytranika.sk/clanok/<slug>, inak sa
nájde podľa zhody slov.

Kontrola je len poradná: nič neupravuje ani nezverejňuje. Každý beh sa zapíše do
content_checks.jsonl a počet behov za deň je obmedzený (agent_config.json →
content_check.max_za_den), aby verejný bot nevedel minúť API kredit.

Modul importuje aj Nika server (api/muse.py, endpoint /api/muse/kontrola pre Muse).
Preto pri importe nesmie nič načítať do prostredia — .env bota (Telegram token)
sa načíta len v bot.py a v CLI main().

CLI (volá Claude API):
    ./.venv/bin/python3 content_check.py <subor.txt>
    ./.venv/bin/python3 content_check.py --reel <subor.txt>
"""
import argparse
import json
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import frontmatter
from anthropic import Anthropic
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
NIKA_ROOT = BASE_DIR.parent
RULES_PATH = NIKA_ROOT / "PRAVIDLA_OBSAHU_Muse.md"
PROMPT_PATH = BASE_DIR / "prompts" / "content_check.md"
CONFIG_PATH = BASE_DIR / "agent_config.json"
LOG_PATH = BASE_DIR / "content_checks.jsonl"
KNOWLEDGE_BASE_DIRS = [
    NIKA_ROOT / "znalostna_baza" / "overene",
    NIKA_ROOT / "znalostna_baza" / "vseobecne",
]

DEFAULT_CONFIG = {
    "enabled": True,
    "model": "claude-sonnet-5",
    "effort": "medium",
    "max_tokens": 8000,
    "max_za_den": 40,
    "max_znakov": 6000,
}

KIND_LABELS = {
    "post": "Facebook príspevok (text)",
    "reel": "Reel / video (k dispozícii je len popis alebo hovorený text, obraz ani zvuk nevidíš)",
    "story": "Facebook príbeh / story (k dispozícii je len text, obraz nevidíš)",
}
VERDICTS = ("ok", "upravit", "nezverejnovat")
VERDICT_LABELS = {
    "ok": "✅ V poriadku",
    "upravit": "✏️ Treba upraviť",
    "nezverejnovat": "⛔ Takto nezverejňovať",
}

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "verdikt": {"type": "string", "enum": list(VERDICTS)},
        "zhrnutie": {"type": "string"},
        "problemy": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "zavaznost": {"type": "string", "enum": ["vazne", "drobne"]},
                    "pravidlo": {"type": "string"},
                    "citacia": {"type": "string"},
                    "preco": {"type": "string"},
                    "oprava": {"type": "string"},
                },
                "required": ["zavaznost", "pravidlo", "citacia", "preco", "oprava"],
                "additionalProperties": False,
            },
        },
        "nemozem_overit": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["verdikt", "zhrnutie", "problemy", "nemozem_overit"],
    "additionalProperties": False,
}

LINK_RE = re.compile(r"chytranika\.sk/clanok/([a-z0-9-]+)", re.I)
STOP_WORDS = {
    "a", "aj", "ale", "alebo", "ako", "by", "do", "je", "ju", "k", "ked", "len", "ma",
    "na", "nie", "o", "od", "po", "pre", "pri", "sa", "si", "su", "s", "so", "ta", "tak",
    "to", "tu", "uz", "v", "vo", "z", "za", "ze", "co", "ten", "tie", "ich", "mi", "vam",
    "este", "potom", "takze", "ktory", "ktora", "ktore", "smart", "domacnost", "domacnosti",
}


def load_config() -> dict:
    try:
        config = json.loads(CONFIG_PATH.read_text(encoding="utf-8")).get("content_check", {})
    except FileNotFoundError:
        config = {}
    return {**DEFAULT_CONFIG, **config}


def _words(text: str) -> set[str]:
    plain = unicodedata.normalize("NFKD", text.lower())
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    return {w for w in re.findall(r"[a-z0-9]{3,}", plain) if w not in STOP_WORDS}


@dataclass
class Article:
    slug: str
    stav: str
    nazov: str
    text: str


def load_articles() -> dict[str, Article]:
    articles = {}
    for directory in KNOWLEDGE_BASE_DIRS:
        for path in sorted(directory.glob("*.md")):
            try:
                post = frontmatter.load(path)
            except Exception:
                logger.warning("Článok %s sa nedá načítať", path.name)
                continue
            slug = str(post.get("slug") or path.stem)
            articles[slug] = Article(
                slug=slug,
                stav=str(post.get("stav") or directory.name),
                nazov=str(post.get("nazov") or slug),
                text=post.content,
            )
    return articles


def find_article(text: str, articles: dict[str, Article]) -> tuple[Article | None, str]:
    """Vráti (článok, ako sa našiel). Odkaz v texte má prednosť pred odhadom."""
    match = LINK_RE.search(text)
    if match and match.group(1).lower() in articles:
        return articles[match.group(1).lower()], "odkaz v texte"

    words = _words(text)
    if not words:
        return None, "nenašiel sa"
    best, best_score = None, 0.0
    for article in articles.values():
        title_words = _words(article.nazov + " " + article.slug.replace("-", " "))
        body_words = _words(article.text)
        score = 3 * len(words & title_words) + len(words & body_words) / max(len(words), 1) * 10
        if score > best_score:
            best, best_score = article, score
    if best is None or best_score < 4:
        return None, "nenašiel sa"
    return best, "odhad podľa zhody slov"


@dataclass
class CheckResult:
    kind: str
    source: str
    text: str
    model: str
    ok: bool = False
    error: str | None = None
    article: Article | None = None
    article_how: str = ""
    data: dict | None = None
    extra: dict = field(default_factory=dict)
    limit_reached: bool = False   # odmietnuté pre denný limit (API vráti 429, nie 503)


def _call_model(system: str, user: str, config: dict) -> dict:
    client = Anthropic()
    response = client.messages.create(
        model=config["model"],
        max_tokens=config["max_tokens"],
        output_config={
            "effort": config["effort"],
            "format": {"type": "json_schema", "schema": OUTPUT_SCHEMA},
        },
        system=system,
        messages=[{"role": "user", "content": user}],
    )
    if response.stop_reason != "end_turn":
        raise RuntimeError(f"Model skončil so stop_reason={response.stop_reason}")
    text = next(block.text for block in response.content if block.type == "text")
    return json.loads(text)


def _build_system() -> str:
    return (PROMPT_PATH.read_text(encoding="utf-8")
            + "\n\n# PRAVIDLÁ OBSAHU NIKY\n\n"
            + RULES_PATH.read_text(encoding="utf-8"))


def _build_user(kind: str, text: str, article: Article | None, how: str) -> str:
    if article:
        article_part = (f"Článok ({how}): {article.nazov}\nslug: {article.slug}\n"
                        f"stav: {article.stav}\n<<<\n{article.text}\n>>>")
    else:
        article_part = ("Článok: žiadny sa nenašiel. Akékoľvek konkrétne číslo alebo "
                        "technické tvrdenie v texte je preto neoverené.")
    return f"""Druh obsahu: {KIND_LABELS[kind]}

Text na kontrolu:
<<<
{text}
>>>

{article_part}"""


def today_count(source: str | None = None) -> int:
    """Počet dnešných volaní modelu (UTC deň); so source len z daného zdroja."""
    if not LOG_PATH.exists():
        return 0
    today = datetime.now(timezone.utc).date().isoformat()
    count = 0
    for line in LOG_PATH.read_text(encoding="utf-8").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if (entry.get("timestamp", "").startswith(today) and entry.get("called_model")
                and (source is None or entry.get("source") == source)):
            count += 1
    return count


def _validate(raw: dict) -> dict:
    if raw.get("verdikt") not in VERDICTS:
        raise ValueError(f"Neznámy verdikt: {raw.get('verdikt')}")
    problems = [p for p in raw.get("problemy", []) if p.get("preco", "").strip()][:8]
    verdict = raw["verdikt"]
    # verdikt „ok" s vážnym problémom je protirečenie — rozhodne problém
    if verdict == "ok" and any(p["zavaznost"] == "vazne" for p in problems):
        verdict = "upravit"
    return {
        "verdikt": verdict,
        "zhrnutie": raw.get("zhrnutie", "").strip(),
        "problemy": problems,
        "nemozem_overit": [x.strip() for x in raw.get("nemozem_overit", []) if x.strip()][:5],
    }


def _log(result: CheckResult, called_model: bool) -> None:
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "source": result.source,
        "kind": result.kind,
        "model": result.model,
        "called_model": called_model,
        "ok": result.ok,
        "error": result.error,
        "article": result.article.slug if result.article else None,
        "article_how": result.article_how,
        "text": result.text[:3000],
        **result.extra,
    }
    if result.ok:
        entry["result"] = result.data
    try:
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        logger.exception("Zápis do %s zlyhal", LOG_PATH.name)


def check(
    text: str,
    kind: str = "post",
    source: str = "manual",
    extra: dict | None = None,
    call_model: Callable[[str, str, dict], dict] = _call_model,
    article_override: tuple[Article | None, str] | None = None,
) -> CheckResult:
    """Skontroluje text. Nikdy nevyhodí výnimku — chyba skončí ako ok=False s error.

    article_override=(článok alebo None, ako sa určil) preskočí hľadanie článku —
    API ho určí z article_url a pri neplatnom odkaze nechce odhad podľa slov.
    """
    config = load_config()
    text = text.strip()
    result = CheckResult(kind=kind, source=source, text=text, model=config["model"],
                         extra=extra or {})
    called = False
    try:
        if not config["enabled"]:
            raise RuntimeError("kontrola je vypnutá v agent_config.json")
        if not text:
            raise ValueError("prázdny text")
        if len(text) > config["max_znakov"]:
            raise ValueError(f"text je dlhší ako {config['max_znakov']} znakov")
        if today_count() >= config["max_za_den"]:
            result.limit_reached = True
            raise RuntimeError(f"denný limit {config['max_za_den']} kontrol je vyčerpaný")
        if article_override is not None:
            result.article, result.article_how = article_override
        else:
            result.article, result.article_how = find_article(text, load_articles())
        called = True
        raw = call_model(_build_system(),
                         _build_user(kind, text, result.article, result.article_how), config)
        result.data = _validate(raw)
        result.ok = True
    except Exception as exc:
        logger.exception("Kontrola obsahu (%s) zlyhala", source)
        result.ok = False
        result.data = None
        result.error = f"{type(exc).__name__}: {exc}"
    _log(result, called)
    return result


def format_report(result: CheckResult, title: str = "") -> str:
    """Správa do Telegramu (obyčajný text, bez parse_mode)."""
    head = f"{title}\n" if title else ""
    if not result.ok:
        return f"{head}⚠️ Kontrola neprebehla: {result.error}"
    data = result.data
    lines = [f"{head}{VERDICT_LABELS[data['verdikt']]}"]
    if data["zhrnutie"]:
        lines.append(data["zhrnutie"])
    if result.article:
        lines.append(f"📄 Článok: {result.article.nazov} ({result.article.stav}, {result.article_how})")
    else:
        lines.append("📄 Článok sa nenašiel — čísla a tvrdenia nebolo s čím porovnať.")
    for i, p in enumerate(data["problemy"], start=1):
        mark = "🔴" if p["zavaznost"] == "vazne" else "🟡"
        lines.append(f"\n{mark} {i}. {p['pravidlo']}")
        if p["citacia"].strip():
            lines.append(f"   „{p['citacia'].strip()}“")
        lines.append(f"   Prečo: {p['preco'].strip()}")
        if p["oprava"].strip():
            lines.append(f"   Návrh: {p['oprava'].strip()}")
    if data["nemozem_overit"]:
        lines.append("\n👀 Over sám: " + "; ".join(data["nemozem_overit"]))
    return "\n".join(lines)


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Kontrola textu podľa pravidiel obsahu Niky.")
    parser.add_argument("path", help="Súbor s textom príspevku")
    parser.add_argument("--reel", action="store_true", help="Text je popis/scenár Reelu")
    args = parser.parse_args()
    path = Path(args.path)
    result = check(path.read_text(encoding="utf-8"), kind="reel" if args.reel else "post",
                   source=f"cli:{path.name}")
    print(format_report(result))


if __name__ == "__main__":
    main()
