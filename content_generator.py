"""Generuje draft FB postu z jedného článku Nika znalostnej bázy. Testovateľné cez CLI."""
import argparse
import json
import os
from pathlib import Path

import frontmatter
from anthropic import Anthropic
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
NIKA_ROOT = BASE_DIR.parent
KNOWLEDGE_BASE_DIRS = [
    NIKA_ROOT / "znalostna_baza" / "overene",
    NIKA_ROOT / "znalostna_baza" / "vseobecne",
]
GROUPS_CONFIG_PATH = BASE_DIR / "groups_config.json"

MODEL = "claude-sonnet-5"

SYSTEM_PROMPT = """Si asistent, ktorý pripravuje návrhy príspevkov do facebookových skupín \
na propagáciu webu chytranika.sk (AI poradca pre smart domácnosť). Dostaneš jeden článok \
zo znalostnej bázy a informácie o skupine, kam post smeruje.

Pravidlá:
- Píš po slovensky, prirodzene, ako bežný člen skupiny, nie ako reklama.
- Vychádzaj VÝHRADNE z faktov v dodanom článku, nič si nedomýšľaj ani nepridávaj.
- Konkrétne čísla a hodnoty (watty, ceny, časy) používaj, len ak sú priamo v článku.
- Rešpektuj tón skupiny presne tak, ako je zadaný.
- Ak je self_promo_allowed pravda, môžeš na konci prirodzene odkázať na chytranika.sk \
  (napr. že tam je viac k téme). Ak nie, žiadny odkaz ani zmienku o webe nepridávaj.
- Rešpektuj poznámky ku skupine (notes), ak nejaké sú.
- Nikdy neradiť zásahy do 230V elektroinštalácie — pri takej téme odkázať na elektrikára.
- Dĺžka: krátky FB post, cca 80-150 slov, žiadne hashtagy, žiadne emoji navyše (max 1-2 ak sedia k tónu).
- Vráť VŽDY iba samotný hotový text postu — žiadne vysvetlenia, meta-komentáre, otázky späť ani
  odmietnutie. Ak sa článok na tému skupiny nehodí úplne priamo, nájdi najbližší uhol pohľadu, ktorý
  ho so skupinou prepája (napr. spotreba energie, riadenie záťaže), a napíš post z tohto uhla."""


def list_article_slugs(kategorie: list[str] | None = None) -> list[str]:
    slugs = []
    for directory in KNOWLEDGE_BASE_DIRS:
        if not directory.exists():
            continue
        for path in directory.glob("*.md"):
            if kategorie:
                post = frontmatter.load(path)
                if post.get("kategoria") not in kategorie:
                    continue
            slugs.append(path.stem)
    return slugs


def find_article(slug: str) -> frontmatter.Post:
    for directory in KNOWLEDGE_BASE_DIRS:
        candidate = directory / f"{slug}.md"
        if candidate.exists():
            return frontmatter.load(candidate)
    raise FileNotFoundError(
        f"Článok so slugom '{slug}' sa nenašiel v {', '.join(str(d) for d in KNOWLEDGE_BASE_DIRS)}"
    )


def load_group(name: str) -> dict:
    config = json.loads(GROUPS_CONFIG_PATH.read_text(encoding="utf-8"))
    for group in config["groups"]:
        if group["name"] == name:
            return group
    raise KeyError(f"Skupina '{name}' nie je v {GROUPS_CONFIG_PATH.name}")


def generate_post(slug: str, group_name: str) -> str:
    article = find_article(slug)
    group = load_group(group_name)

    user_prompt = f"""Skupina: {group['name']}
Tón skupiny: {group['tone']}
Samopropagácia povolená: {group['self_promo_allowed']}
Poznámky ku skupine: {group.get('notes') or '(žiadne)'}

Článok (nazov: {article.get('nazov')}, kategoria: {article.get('kategoria')}, stav: {article.get('stav')}):

{article.content}"""

    client = Anthropic()
    response = client.messages.create(
        model=MODEL,
        max_tokens=600,
        thinking={"type": "disabled"},
        # Sonnet 5 beží bez `effort` na default `high`. Na 80-150 slovový FB post
        # z jedného dodaného článku je to zbytočné — `low` ušetrí tokeny bez
        # dopadu na kvalitu. Ak by posty začali byť ploché, skús "medium".
        output_config={"effort": "low"},
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_prompt}],
    )
    text_blocks = [block.text for block in response.content if block.type == "text"]
    return "\n".join(text_blocks).strip()


def main() -> None:
    parser = argparse.ArgumentParser(description="Vygeneruj draft FB postu z článku Niky.")
    parser.add_argument("slug", help="Slug článku v znalostnej báze (bez .md)")
    parser.add_argument("group_name", help="Presný názov skupiny z groups_config.json")
    args = parser.parse_args()

    draft = generate_post(args.slug, args.group_name)
    print(draft)


if __name__ == "__main__":
    main()
