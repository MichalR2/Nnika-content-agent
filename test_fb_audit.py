"""Testy fb_audit.fetch_new bez siete: Reel medzi príspevkami a UTM v odkaze."""
import unittest
from unittest import mock

import fb_audit

URL = "https://chytranika.sk/clanok/homey-schedules"


def falosny_get(path, token, **params):
    if path.endswith("/posts"):
        return {"data": [
            {"id": "1_111", "message": f"Text príspevku\n{URL}",
             "created_time": "2026-12-14T10:00:00+0000", "permalink_url": "p1"},
            {"id": "1_222", "message": f"Popis Reelu\n{URL}?utm_source=facebook&utm_medium=reel"
                                       "&utm_campaign=clanok-homey-schedules",
             "created_time": "2026-12-14T12:00:00+0000", "permalink_url": "p2"},
        ]}
    return {"data": [
        {"id": "999", "description": "Popis Reelu", "post_id": "222", "published": True,
         "created_time": "2026-12-14T12:00:00+0000"},
    ]}


class FetchNewTest(unittest.TestCase):
    def setUp(self):
        stav = {"checked": [], "last_run": "2026-12-14T09:00:00+00:00"}
        with mock.patch.object(fb_audit, "_get", falosny_get):
            self.polozky = {i["id"]: i for i in fb_audit.fetch_new("1", "t", stav)}

    def test_reel_medzi_prispevkami_sa_kontroluje_ako_reel(self):
        self.assertEqual(self.polozky["1_111"]["kind"], "post")
        self.assertEqual(self.polozky["1_222"]["kind"], "reel")
        self.assertEqual(len(self.polozky), 2)   # Reel nie je dvakrát

    def test_utm_sa_pred_kontrolou_odstrani(self):
        self.assertTrue(self.polozky["1_222"]["text"].endswith(URL))

    def test_iny_odkaz_ostane(self):
        self.assertEqual(fb_audit._bez_utm("https://example.com/?utm_x=1"),
                         "https://example.com/?utm_x=1")


if __name__ == "__main__":
    unittest.main()
