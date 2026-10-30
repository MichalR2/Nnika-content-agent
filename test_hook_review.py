"""Testy hook review.

Bez API (rýchle, zadarmo):
    ./.venv/bin/python3 -m unittest test_hook_review -v
Ostrý beh na dvoch vzorkách (volá Claude API, vypíše pred/po):
    ./.venv/bin/python3 test_hook_review.py --live
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import hook_review

NIKA_ROOT = Path(__file__).resolve().parent.parent
VIDEO_RGB = NIKA_ROOT / "video" / "nika_vysvetluje_01.md"
LED_SLUG = "led-blika-na-stmievaci"
LED_GROUP = "STAVIAME SVOJPOMOCNE (sk)"

DRAFT = """Mám doma stmievač a po výmene žiaroviek za LED mi to začalo blikať, tak som to riešil.

Ukázalo sa, že stmievač za to väčšinou nemôže. Najprv over, či je žiarovka stmievateľná.
Potom či to nie je smart žiarovka a nakoniec kalibráciu stmievača.

Výmenu stmievača nechajte elektrikárovi."""

SCRIPT = """# NIKA VYSVETĽUJE #9 — Test

Hovorený scenár k videu.

## ÚVOD

Ahojte, som Nika. Som umelá inteligencia.

Dnes si ukážeme niečo užitočné.
"""


def fake_output(promise_ok: bool = True, **overrides) -> dict:
    output = {
        "scores": {"delay": 2, "confusion": 4, "irrelevance": 3, "disinterest": 2},
        "weaknesses": ["pointa až na konci vety", "chýba prísľub", "osobný úvod", "navyše"],
        "improved_hook": "LED na stmievači bliká?  Stmievač to väčšinou nie je.",
        "alternatives": ["Tri veci over skôr, než kúpiš nový stmievač.", "Bliká LED po výmene?"],
        "changes": "Pointa ide na začiatok a pribudol konkrétny prísľub.",
        "promise_check": {"ok": promise_ok, "reason": "Draft všetky tri kontroly obsahuje."},
    }
    output.update(overrides)
    return output


class HookReviewOfflineTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log_path = Path(tmp.name) / "hook_reviews.jsonl"
        patcher = mock.patch.object(hook_review, "LOG_PATH", self.log_path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def log_entries(self) -> list[dict]:
        return [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines()]

    def test_extract_post_hook_is_first_line(self):
        self.assertEqual(
            hook_review.extract_post_hook("\n\n  Prvý riadok.  \nDruhý"), "Prvý riadok."
        )

    def test_extract_video_hook_is_first_spoken_sentence(self):
        self.assertEqual(hook_review.extract_video_hook(SCRIPT), "Ahojte, som Nika.")

    def test_hook_replaced_and_rest_untouched(self):
        result = hook_review.review(DRAFT, draft_id="x1", call_model=lambda *a: fake_output())
        self.assertTrue(result.promise_ok)
        self.assertTrue(result.final_text.startswith("LED na stmievači bliká? Stmievač"))
        self.assertTrue(result.final_text.endswith(DRAFT.split("\n", 1)[1]))
        self.assertEqual(len(result.data["weaknesses"]), 3)

    def test_video_review_is_only_suggestion(self):
        result = hook_review.review(
            SCRIPT, kind="video", draft_id="v1", call_model=lambda *a: fake_output()
        )
        self.assertTrue(result.promise_ok)
        self.assertFalse(result.applied)
        self.assertEqual(result.final_text, SCRIPT)
        self.assertIn("scenár neupravený", hook_review.format_note(result))
        self.assertFalse(self.log_entries()[0]["applied"])

    def test_promise_fail_keeps_original_and_marks_note(self):
        result = hook_review.review(
            DRAFT, draft_id="x2", call_model=lambda *a: fake_output(promise_ok=False)
        )
        self.assertTrue(result.ok)
        self.assertFalse(result.promise_ok)
        self.assertEqual(result.final_text, DRAFT)
        note = hook_review.format_note(result)
        self.assertIn("HOOK NESEDÍ S OBSAHOM", note)
        self.assertIn("Navrhnutý (nepoužitý)", note)
        self.assertEqual(self.log_entries()[0]["new_hook"], result.original_hook)

    def test_model_error_returns_draft_unchanged(self):
        def boom(*args):
            raise RuntimeError("API nedostupné")

        result = hook_review.review(DRAFT, draft_id="x3", call_model=boom)
        self.assertFalse(result.ok)
        self.assertEqual(result.final_text, DRAFT)
        self.assertIn("neprebehla", hook_review.format_note(result))
        entry = self.log_entries()[0]
        self.assertFalse(entry["ok"])
        self.assertIn("RuntimeError", entry["error"])

    def test_invalid_output_counts_as_failure(self):
        result = hook_review.review(
            DRAFT, draft_id="x4", call_model=lambda *a: fake_output(alternatives=["len jedna"])
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.final_text, DRAFT)

    def test_log_entry_has_required_fields(self):
        hook_review.review(DRAFT, draft_id="x5", call_model=lambda *a: fake_output())
        entry = self.log_entries()[0]
        for key in ("draft_id", "original_hook", "new_hook", "scores", "promise_check"):
            self.assertIn(key, entry)
        self.assertEqual(entry["draft_id"], "x5")

    def test_disabled_in_config_skips_model(self):
        with mock.patch.object(hook_review, "load_config", return_value={
            **hook_review.DEFAULT_CONFIG, "enabled": False,
        }):
            result = hook_review.review(DRAFT, call_model=lambda *a: self.fail("volal model"))
        self.assertFalse(result.ok)
        self.assertEqual(result.final_text, DRAFT)


def print_review(title: str, result: hook_review.HookReview) -> None:
    print("=" * 70)
    print(title)
    print("=" * 70)
    print(f"PRED: {result.original_hook}")
    print(f"PO:   {result.applied_hook if result.ok else result.original_hook}")
    print()
    print(hook_review.format_note(result))
    if result.ok:
        print(f"\npromise_check: {result.data['promise_check']}")
    print()


def run_live() -> None:
    import content_generator

    draft = content_generator.generate_post(LED_SLUG, LED_GROUP)
    result = hook_review.review(draft, kind="post", draft_id=f"test-{LED_SLUG}")
    print_review(f"FB DRAFT — {LED_SLUG} → {LED_GROUP}", result)
    print("--- celý draft po úprave ---")
    print(result.final_text)
    print()

    script = VIDEO_RGB.read_text(encoding="utf-8")
    result = hook_review.review(script, kind="video", draft_id=f"test-{VIDEO_RGB.stem}")
    print_review(f"VIDEO — {VIDEO_RGB.name}", result)


if __name__ == "__main__":
    if "--live" in sys.argv:
        run_live()
    else:
        unittest.main()
