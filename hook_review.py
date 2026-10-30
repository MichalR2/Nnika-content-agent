"""Hook review: posúdi a opraví úvod draftu podľa štyroch diagnostík (delay, confusion,
irrelevance, disinterest). FB post = prvý riadok, video scenár = prvá veta rozprávania.

Prompt je v prompts/hook_review.md, model a effort v agent_config.json, každé review
sa zapíše do hook_reviews.jsonl. Keď review zlyhá, vráti výsledok s ok=False a draft
ostáva bez úpravy — volajúci (bot) ho pošle ďalej s poznámkou.

Testovateľné cez CLI (nič neupravuje, len vypíše pred/po):
    ./.venv/bin/python3 hook_review.py <subor>           # FB draft (čistý text)
    ./.venv/bin/python3 hook_review.py --video <subor.md>  # scenár „Nika vysvetľuje"
"""
import argparse
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from anthropic import Anthropic
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
PROMPT_PATH = BASE_DIR / "prompts" / "hook_review.md"
CONFIG_PATH = BASE_DIR / "agent_config.json"
LOG_PATH = BASE_DIR / "hook_reviews.jsonl"

DEFAULT_CONFIG = {
    "enabled": True,
    "model": "claude-sonnet-5",
    "effort": "medium",
    "max_tokens": 8000,
}

DIAGNOSTICS = ("delay", "confusion", "irrelevance", "disinterest")
DIAGNOSTIC_LABELS = {
    "delay": "pointa",
    "confusion": "jasnosť",
    "irrelevance": "relevancia",
    "disinterest": "zvedavosť",
}
KIND_LABELS = {"post": "Facebook príspevok", "video": "scenár krátkeho videa"}

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "scores": {
            "type": "object",
            "properties": {
                name: {"type": "integer", "enum": [1, 2, 3, 4, 5]} for name in DIAGNOSTICS
            },
            "required": list(DIAGNOSTICS),
            "additionalProperties": False,
        },
        "weaknesses": {"type": "array", "items": {"type": "string"}},
        "improved_hook": {"type": "string"},
        "alternatives": {"type": "array", "items": {"type": "string"}},
        "changes": {"type": "string"},
        "promise_check": {
            "type": "object",
            "properties": {"ok": {"type": "boolean"}, "reason": {"type": "string"}},
            "required": ["ok", "reason"],
            "additionalProperties": False,
        },
    },
    "required": [
        "scores", "weaknesses", "improved_hook", "alternatives", "changes", "promise_check",
    ],
    "additionalProperties": False,
}


def load_config() -> dict:
    try:
        config = json.loads(CONFIG_PATH.read_text(encoding="utf-8")).get("hook_review", {})
    except FileNotFoundError:
        config = {}
    return {**DEFAULT_CONFIG, **config}


def extract_post_hook(text: str) -> str:
    """Prvý neprázdny riadok draftu — to, čo je na FB vidno nad „Zobraziť viac"."""
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    return ""


def extract_video_hook(text: str) -> str:
    """Prvá veta rozprávania: prvý odsek pod prvým nadpisom „## " v scenári.

    Ak scenár nadpisy nemá, berie sa prvý odsek celého textu.
    """
    lines = text.splitlines()
    start = next((i + 1 for i, line in enumerate(lines) if line.startswith("## ")), 0)
    for line in lines[start:]:
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            match = re.match(r"^.+?[.!?…](?=\s|$)", stripped)
            return match.group(0) if match else stripped
    return ""


def replace_hook(text: str, old_hook: str, new_hook: str) -> str:
    index = text.find(old_hook)
    if index == -1:
        raise ValueError("Pôvodný hook sa v texte nenašiel.")
    return text[:index] + new_hook + text[index + len(old_hook):]


def _clean_line(value: str) -> str:
    return " ".join(value.split())


@dataclass
class HookReview:
    kind: str
    draft_id: str
    original_text: str
    original_hook: str
    model: str
    ok: bool = False
    error: str | None = None
    data: dict | None = None

    @property
    def promise_ok(self) -> bool:
        return self.ok and self.data["promise_check"]["ok"]

    @property
    def applied_hook(self) -> str:
        return self.data["improved_hook"] if self.promise_ok else self.original_hook

    @property
    def applied(self) -> bool:
        """Hook sa do textu vkladá len pri FB poste. Pri videu je review iba návrh —
        nová prvá veta by sa bila so zvyškom úvodu, ten treba prestavať ručne."""
        return self.promise_ok and self.kind != "video"

    @property
    def final_text(self) -> str:
        if not self.applied:
            return self.original_text
        return replace_hook(self.original_text, self.original_hook, self.applied_hook)


def _validate(raw: dict) -> dict:
    """Overí výstup modelu nad rámec schémy (počty položiek, prázdne texty)."""
    scores = {name: int(raw["scores"][name]) for name in DIAGNOSTICS}
    if any(not 1 <= value <= 5 for value in scores.values()):
        raise ValueError(f"Skóre mimo rozsahu 1-5: {scores}")

    improved = _clean_line(raw["improved_hook"])
    alternatives = [_clean_line(a) for a in raw["alternatives"] if a.strip()][:2]
    if not improved:
        raise ValueError("Model nevrátil improved_hook.")
    if len(alternatives) < 2:
        raise ValueError(f"Model vrátil {len(alternatives)} alternatív namiesto 2.")

    return {
        "scores": scores,
        "weaknesses": [w.strip() for w in raw["weaknesses"] if w.strip()][:3],
        "improved_hook": improved,
        "alternatives": alternatives,
        "changes": raw["changes"].strip(),
        "promise_check": {
            "ok": bool(raw["promise_check"]["ok"]),
            "reason": raw["promise_check"]["reason"].strip(),
        },
    }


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


def _build_user_prompt(kind: str, hook: str, text: str) -> str:
    return f"""Druh textu: {KIND_LABELS[kind]}

Hook na posúdenie:
<<<
{hook}
>>>

Celý text (hook je jeho začiatok, zvyšok je obsah, ktorý musí hook držať):
<<<
{text}
>>>"""


def _log(result: HookReview) -> None:
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "draft_id": result.draft_id,
        "kind": result.kind,
        "model": result.model,
        "ok": result.ok,
        "error": result.error,
        "original_hook": result.original_hook,
        "new_hook": result.applied_hook if result.ok else result.original_hook,
        "applied": result.applied,
    }
    if result.ok:
        entry.update(
            {
                "improved_hook": result.data["improved_hook"],
                "alternatives": result.data["alternatives"],
                "scores": result.data["scores"],
                "weaknesses": result.data["weaknesses"],
                "changes": result.data["changes"],
                "promise_check": result.data["promise_check"],
            }
        )
    try:
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        logger.exception("Zápis do %s zlyhal", LOG_PATH.name)


def review(
    text: str,
    kind: str = "post",
    draft_id: str = "",
    call_model: Callable[[str, str, dict], dict] = _call_model,
) -> HookReview:
    """Posúdi hook. Nikdy nevyhodí výnimku — chyba skončí ako ok=False s error."""
    config = load_config()
    hook = extract_video_hook(text) if kind == "video" else extract_post_hook(text)
    result = HookReview(
        kind=kind,
        draft_id=draft_id,
        original_text=text,
        original_hook=hook,
        model=config["model"],
    )

    if not config["enabled"]:
        result.error = "vypnuté v agent_config.json"
        return result

    try:
        if not hook:
            raise ValueError("Text nemá žiadny hook (je prázdny).")
        system = PROMPT_PATH.read_text(encoding="utf-8")
        raw = call_model(system, _build_user_prompt(kind, hook, text), config)
        result.data = _validate(raw)
        result.ok = True
        result.final_text  # overí, že sa hook dá nahradiť
    except Exception as exc:
        logger.exception("Hook review pre %s zlyhalo", draft_id or "(bez id)")
        result.ok = False
        result.data = None
        result.error = f"{type(exc).__name__}: {exc}"

    _log(result)
    return result


def format_note(result: HookReview) -> str:
    """Poznámka pod draft do Telegramu (obyčajný text, bez parse_mode)."""
    if not result.ok:
        reason = (result.error or "neznáma chyba").split(":", 1)[0]
        return f"⚠️ Hook review neprebehla ({reason}) — draft je bez úpravy."

    data = result.data
    scores = " · ".join(
        f"{DIAGNOSTIC_LABELS[name]} {data['scores'][name]}/5" for name in DIAGNOSTICS
    )
    lines = []
    if result.promise_ok and result.kind == "video":
        lines.append(f"🪝 Návrh hooku (scenár neupravený): „{data['improved_hook']}“")
        lines.append(f"Čo mení: {data['changes']}")
        lines.append(f"Pôvodný: „{result.original_hook}“")
    elif result.promise_ok:
        lines.append(f"🪝 Hook: {data['changes']}")
        lines.append(f"Pôvodný: „{result.original_hook}“")
    else:
        lines.append("⚠️ HOOK NESEDÍ S OBSAHOM — ponechaný pôvodný hook.")
        lines.append(f"Dôvod: {data['promise_check']['reason']}")
        lines.append(f"Navrhnutý (nepoužitý): „{data['improved_hook']}“")
        lines.append(f"Čo menil: {data['changes']}")
    lines.append(f"Skóre pôvodného (5 = ok): {scores}")
    if data["weaknesses"]:
        lines.append("Slabiny: " + "; ".join(data["weaknesses"]))
    lines.append("Alternatívy:")
    lines.extend(f"{i}) {alt}" for i, alt in enumerate(data["alternatives"], start=1))
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Hook review draftu alebo video scenára.")
    parser.add_argument("path", help="Súbor s draftom (FB) alebo scenárom (--video)")
    parser.add_argument("--video", action="store_true", help="Vstup je video scenár")
    args = parser.parse_args()

    path = Path(args.path)
    kind = "video" if args.video else "post"
    result = review(path.read_text(encoding="utf-8"), kind=kind, draft_id=path.stem)

    print(f"PRED: {result.original_hook}")
    print(f"PO:   {result.applied_hook if result.ok else result.original_hook}")
    print()
    print(format_note(result))
    if result.applied:
        print("\n--- celý text po úprave ---")
        print(result.final_text)


if __name__ == "__main__":
    main()
