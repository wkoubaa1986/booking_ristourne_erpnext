"""Travail n° 24 : ERPNext prévient product-search de chaque changement d'article.

`unittest.TestCase` pur, SANS site : frappe.conf, la file d'attente et le service sont simulés.
Lancer : `../../env/bin/python -m unittest booking_ristourne.tests.test_product_search_index` (depuis apps/booking_ristourne).
"""
import hashlib
import hmac
import json
import unittest
from unittest.mock import MagicMock, patch

import frappe
import requests

from booking_ristourne import product_search_index as PSI

CONF = frappe._dict({"product_search_webhook_url": "http://ps.test/", "product_search_webhook_secret": "s3cret"})


def article(nom, modele=None):
    doc = frappe._dict({"name": nom, "variant_of": modele})
    return doc


class _Base(unittest.TestCase):
    def setUp(self):
        self.conf = patch.object(frappe, "conf", CONF).start()
        self.flags = patch.object(frappe, "flags", frappe._dict()).start()
        self.file = patch.object(frappe, "enqueue").start()
        self.log = patch.object(frappe, "log_error").start()
        patch.object(frappe, "get_traceback", return_value="trace").start()

    def tearDown(self):
        patch.stopall()

    def evenements(self):
        return [c.kwargs["evt"] for c in self.file.call_args_list]


class TestEvenements(_Base):
    def test_enregistrement_upsert_apres_commit_dedouble(self):
        PSI.apres_enregistrement(article("JET-100M"))
        kw = self.file.call_args.kwargs
        self.assertEqual(self.file.call_args.args[0], "booking_ristourne.product_search_index.envoyer")
        self.assertTrue(kw["enqueue_after_commit"])
        self.assertEqual((kw["job_id"], kw["deduplicate"]), ("product_search_index::upsert::JET-100M", True))
        self.assertEqual((kw["evt"]["event"], kw["evt"]["item_code"]), ("upsert", "JET-100M"))
        self.assertNotIn("old_item_code", kw["evt"])

    def test_variante_relit_son_modele(self):
        PSI.apres_enregistrement(article("AP-SM-Blanc", "AP-SM"))
        self.assertEqual(self.evenements()[0]["item_code"], "AP-SM")

    def test_renommage(self):
        PSI.apres_renommage(article("Ad-MB-25L"), "after_rename", "Ad-25L", "Ad-MB-25L", False)
        evt = self.evenements()[0]
        self.assertEqual((evt["event"], evt["item_code"], evt["old_item_code"]), ("rename", "Ad-MB-25L", "Ad-25L"))
        self.assertNotIn("job_id", self.file.call_args.kwargs)      # jamais dédoublé avec un upsert

    def test_renommage_fusion_aussi_un_renommage(self):
        PSI.apres_renommage(article("Ad-MB-25L"), "after_rename", "Ad-25L", "Ad-MB-25L", True)
        self.assertEqual(self.evenements()[0]["event"], "rename")

    def test_renommage_d_une_variante_relit_le_modele(self):
        PSI.apres_renommage(article("AP-SM-N", "AP-SM"), "after_rename", "AP-SM-Noir", "AP-SM-N", False)
        self.assertEqual([(e["event"], e["item_code"]) for e in self.evenements()], [("upsert", "AP-SM")])

    def test_suppression(self):
        PSI.a_la_suppression(article("Vieux-Code"))
        self.assertEqual([(e["event"], e["item_code"]) for e in self.evenements()], [("delete", "Vieux-Code")])

    def test_suppression_d_une_variante_relit_le_modele(self):
        PSI.a_la_suppression(article("AP-SM-Blanc", "AP-SM"))
        self.assertEqual([(e["event"], e["item_code"]) for e in self.evenements()], [("upsert", "AP-SM")])

    def test_event_id_unique(self):
        PSI.apres_enregistrement(article("A"))
        PSI.apres_enregistrement(article("B"))
        ids = [e["event_id"] for e in self.evenements()]
        self.assertEqual(len(set(ids)), 2)


class TestInerte(_Base):
    def test_sans_reglages_rien(self):
        with patch.object(frappe, "conf", frappe._dict()):
            PSI.apres_enregistrement(article("JET-100M"))
        self.file.assert_not_called()

    def test_url_sans_secret_rien(self):
        with patch.object(frappe, "conf", frappe._dict({"product_search_webhook_url": "http://ps.test"})):
            PSI.apres_enregistrement(article("JET-100M"))
        self.file.assert_not_called()

    def test_l_url_de_recherche_ne_suffit_pas(self):
        """Le dev cherche dans la PROD (product_search_url) : il ne doit jamais lui envoyer ses articles."""
        with patch.object(frappe, "conf", frappe._dict({"product_search_url": "http://prod",
                                                        "product_search_webhook_secret": "s"})):
            PSI.apres_enregistrement(article("JET-100M"))
        self.file.assert_not_called()

    def test_pendant_une_migration_rien(self):
        for drapeau in ("in_install", "in_migrate", "in_patch", "in_uninstall"):
            with patch.object(frappe, "flags", frappe._dict({drapeau: True})):
                PSI.apres_enregistrement(article("JET-100M"))
        self.file.assert_not_called()

    def test_redis_absent_n_empeche_pas_l_enregistrement(self):
        self.file.side_effect = ConnectionError("redis")
        PSI.apres_enregistrement(article("JET-100M"))                 # ne lève pas
        self.assertEqual(self.log.call_args.kwargs["title"], PSI.TITRE_ERREUR)


class TestEnvoi(_Base):
    def _ok(self, code=202):
        return MagicMock(status_code=code, text="")

    def test_appel_signe(self):
        evt = PSI.evenement("rename", "Ad-MB-25L", ancien="Ad-25L")
        with patch.object(requests, "post", return_value=self._ok()) as post, \
                patch.object(PSI.time, "time", return_value=1765640000.4):
            self.assertTrue(PSI.envoyer(evt))
        url, kw = post.call_args.args[0], post.call_args.kwargs
        self.assertEqual(url, "http://ps.test/sync/webhook/erpnext")
        corps = kw["data"]
        self.assertEqual(json.loads(corps), evt)
        self.assertEqual(kw["headers"]["X-Timestamp"], "1765640000")
        attendue = hmac.new(b"s3cret", b"1765640000." + corps, hashlib.sha256).hexdigest()
        self.assertEqual(kw["headers"]["X-Signature"], attendue)
        self.assertEqual(kw["timeout"], PSI.DELAIS)

    def test_refus_journalise_sans_lever(self):
        with patch.object(requests, "post", return_value=MagicMock(status_code=401, text="signature")):
            self.assertFalse(PSI.envoyer(PSI.evenement("upsert", "A")))
        self.assertIn("HTTP 401", self.log.call_args.kwargs["message"])

    def test_injoignable_journalise_sans_lever(self):
        with patch.object(requests, "post", side_effect=requests.ConnectionError("refusé")):
            self.assertFalse(PSI.envoyer(PSI.evenement("upsert", "A")))
        self.assertIn("injoignable", self.log.call_args.kwargs["message"])

    def test_reglages_retires_entre_temps(self):
        with patch.object(frappe, "conf", frappe._dict()), patch.object(requests, "post") as post:
            self.assertFalse(PSI.envoyer(PSI.evenement("upsert", "A")))
        post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
