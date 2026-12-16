"""Testy schvaľovania Reelov v Telegrame (súbory, bez siete)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import reel_schvalenie as rs

CID = "a" * 32


class SchvalenieTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.videa = d / "static" / "reels"
        self.videa.mkdir(parents=True)
        for meno, hodnota in (("SCHVALIT", d / "schvalit"), ("ODOSLANE", d / "schvalit" / "odoslane"),
                              ("FRONTA", d / "fronta"), ("VIDEA", self.videa)):
            p = mock.patch.object(rs, meno, hodnota)
            p.start()
            self.addCleanup(p.stop)
        rs.SCHVALIT.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def podklad(self, video, cid=CID):
        (rs.SCHVALIT / f"{cid}.json").write_text(json.dumps(
            {"check_id": cid, "video": str(video), "duration_seconds": 31, "popis": "P"}))

    def test_platne_video_ide_na_odoslanie(self):
        video = self.videa / "muse-x.mp4"
        video.write_bytes(b"mp4")
        self.podklad(video)
        [(subor, data)] = rs.caka_na_odoslanie()
        self.assertEqual(data["video"], video.resolve())
        self.assertIn("31 s", rs.popis_spravy(data))
        rs.oznac_odoslane(subor)
        self.assertEqual(rs.caka_na_odoslanie(), [])

    def test_video_mimo_reels_sa_neposle(self):
        cudzi = Path(self.tmp.name) / "tajne.mp4"
        cudzi.write_bytes(b"x")
        self.podklad(cudzi)
        self.assertEqual(rs.caka_na_odoslanie(), [])
        self.assertTrue((rs.ODOSLANE / f"{CID}.json").exists())

    def test_rozhodnutie(self):
        self.assertEqual(rs.zapis_rozhodnutie(CID, "ok"), "zverejnit")
        data = json.loads((rs.FRONTA / f"rozhod_{CID}.json").read_text())
        self.assertEqual(data, {"check_id": CID, "rozhodnutie": "zverejnit"})
        self.assertEqual(rs.zapis_rozhodnutie(CID, "no"), "zamietnut")

    def test_zle_rozhodnutie(self):
        self.assertIsNone(rs.zapis_rozhodnutie("../x", "ok"))
        self.assertIsNone(rs.zapis_rozhodnutie(CID, "inak"))
        self.assertFalse(rs.FRONTA.exists())


if __name__ == "__main__":
    unittest.main()
