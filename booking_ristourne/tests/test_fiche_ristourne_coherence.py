# -*- coding: utf-8 -*-
"""La fiche conserve la cagnotte acquise et reprend le calcul réel des commandes.

Tests sans écriture métier, sans SMS et sans génération de ristourne annuelle.
"""
from __future__ import annotations

from datetime import datetime
from unittest import TestCase
from unittest.mock import Mock, patch

import frappe

from booking_ristourne import comptes_lies as L
from booking_ristourne import journal
from booking_ristourne import ristourne as R
from booking_ristourne import sales_order as S


class TestMontantsDeLaFiche(TestCase):
    def _situation(self, actives=None, usages=None, comptes=None, jour="2026-06-08"):
        if actives is None:
            actives = [{"name": "RA-A", "customer": "A", "company": "S", "annual_amount": 1200,
                        "valid_from": "2026-01-01", "valid_to": "2026-12-31"}]
        if usages is None:
            usages = []
        with patch.object(L, "membres", return_value=comptes or ["A"]), \
                patch.object(R, "nowdate", return_value=jour), \
                patch.object(frappe, "get_all", side_effect=[actives, usages]) as lecture:
            result = R.get_customer_ristourne_status("A")
        return result, lecture.call_args_list

    def test_le_detail_conserve_les_montants_utilises(self):
        usages = [{"name": "RU-1", "sales_order": "SO-1", "posting_date": "2026-06-08 14:30:00",
                   "applied_amount": "45.125"},
                  {"name": "RU-2", "sales_order": "SO-2", "posting_date": "2026-06-08 18:30:00",
                   "applied_amount": 14.875}]
        result, calls = self._situation(usages=usages)
        self.assertEqual([r["applied_amount"] for r in result["used_rows"]], [45.125, 14.875])
        self.assertEqual(result["used_total"], 60)
        self.assertEqual(result["available_to_date"], 540)
        self.assertEqual(usages[0]["applied_amount"], "45.125")  # les lignes lues ne sont pas modifiées
        usage_query = calls[1].kwargs
        self.assertEqual(usage_query["filters"]["posting_date"],
                         ["between", ["2026-01-01 00:00:00", "2026-06-08 23:59:59"]])
        self.assertEqual(usage_query["filters"]["company"], "S")
        self.assertEqual(usage_query["filters"]["docstatus"], 1)
        self.assertEqual(usage_query["limit_page_length"], 0)  # pas de solde tronqué après 1 000 utilisations

    def test_une_activation_en_cours_d_annee_a_le_meme_quota_que_la_commande(self):
        active = {"name": "RA-A", "customer": "A", "company": "S", "annual_amount": 1200,
                  "valid_from": "2026-04-15", "valid_to": "2026-12-31"}
        result, calls = self._situation(actives=[active], usages=[{"applied_amount": 75}])
        with patch.object(S, "_sum_used_for_window", return_value=75):
            quota, autorise, utilise, disponible = S._available_net_of_used(active, "2026-06-08")
        self.assertEqual(result["months_elapsed"], 6)
        self.assertEqual(result["accrued_to_date"], autorise)
        self.assertEqual(result["used_total"], utilise)
        self.assertEqual(result["available_to_date"], disponible)
        self.assertEqual(result["period_start"], "2026-04-15")
        self.assertEqual(calls[0].kwargs["order_by"], "valid_from desc")
        self.assertEqual(calls[0].kwargs["limit_page_length"], 1)

    def test_le_disponible_ne_devient_jamais_negatif(self):
        result, _ = self._situation(usages=[{"applied_amount": 700}])
        self.assertEqual(result["used_total"], 700)
        self.assertEqual(result["available_to_date"], 0)

    def test_les_comptes_lies_partagent_leurs_cagnottes_et_utilisations(self):
        actives = [
            {"name": "RA-B", "customer": "B", "company": "S", "annual_amount": 300,
             "valid_from": "2026-04-01", "valid_to": "2026-12-31"},
            {"name": "RA-A", "customer": "A", "company": "S", "annual_amount": 900,
             "valid_from": "2026-01-01", "valid_to": "2026-12-31"},
        ]
        result, calls = self._situation(actives=actives, comptes=["A", "B"], usages=[{"applied_amount": 80}])
        self.assertEqual(result["active_doc"], "RA-A")
        self.assertEqual(result["annual_amount"], 1200)
        self.assertEqual(result["valid_from"], "2026-01-01")
        self.assertEqual(result["available_to_date"], 520)
        self.assertEqual(calls[0].kwargs["limit_page_length"], 0)
        for call in calls:
            self.assertEqual(call.kwargs["filters"]["customer"], ["in", ["A", "B"]])
        self.assertEqual(actives[1]["annual_amount"], 900)

    def test_les_arrondis_restent_a_trois_decimales(self):
        result, _ = self._situation(usages=[{"applied_amount": "33.3334"}], jour="2026-01-05")
        self.assertEqual(result["available_to_date"], 66.667)
        self.assertEqual(result["used_total"], 33.333)

    def test_sans_cagnotte_le_contrat_reste_explicitement_vide(self):
        result, calls = self._situation(actives=[])
        self.assertTrue(result["ok"])
        self.assertFalse(result["has_active"])
        self.assertEqual(result["available_to_date"], 0)
        self.assertEqual(result["used_rows"], [])
        self.assertEqual(len(calls), 1)


class TestMessagesDeLaFiche(TestCase):
    def test_l_historique_affiche_le_montant_et_echappe_les_textes(self):
        html = R._historique_ristourne_html({"has_active": True, "used_rows": [
            {"sales_order": '<script>alert("x")</script>', "posting_date": datetime(2026, 6, 8, 14, 30),
             "applied_amount": 45.125}]})
        self.assertIn("Détail des ristournes utilisées", html)
        self.assertIn("45.125", html)
        self.assertIn("2026-06-08 14:30:00", html)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_l_ecart_d_arrondi_des_details_est_explique_sans_changer_le_total(self):
        status = {"has_active": True, "used_total": 0.667, "used_rows": [
            {"sales_order": "SO-1", "applied_amount": 0.334},
            {"sales_order": "SO-2", "applied_amount": 0.334}]}
        self.assertIn("Montants affichés arrondis au millime", R._historique_ristourne_html(status))
        self.assertEqual(status["used_total"], 0.667)
        status["used_total"] = 0.668
        self.assertNotIn("arrondis au millime", R._historique_ristourne_html(status))

    def test_pas_de_fausse_table_vide_sans_cagnotte(self):
        self.assertEqual(R._historique_ristourne_html({"has_active": False}), "")
        self.assertIn("Aucune ristourne utilisée", R._historique_ristourne_html({"has_active": True}))

    def _message(self, bareme):
        client = frappe._dict(default_price_list="Tarif pro", customer_group="Compte Pro")
        with patch.object(R, "_client_de_la_fiche", return_value="A"), \
                patch.object(frappe, "get_doc", return_value=client), \
                patch.object(frappe.db, "get_value", return_value="RACINE"), \
                patch.object(frappe, "get_all", return_value=[]), \
                patch.object(R, "today", return_value="2026-06-08"), \
                patch.object(R, "find_applicable_ristourne", return_value=bareme), \
                patch.object(R, "get_customer_ristourne_status", return_value={"has_active": True, "used_rows": [
                    {"sales_order": "SO-1", "posting_date": "2026-06-01", "applied_amount": 45.125}],
                    "available_to_date": 538.792}):
            return R.get_info_message("jeton")

    def test_le_message_distingue_l_annee_suivante_sans_doubler_le_disponible(self):
        result = self._message({"name": "BAR-1"})
        self.assertEqual(set(result), {"message", "links_html"})
        self.assertIn("2026", result["message"])
        self.assertIn("2027", result["message"])
        self.assertIn("45.125", result["message"])
        for removed in ("538.792", "3000", "3 000", "250", "automatiquement appliquée", "minimum de"):
            self.assertNotIn(removed, result["message"])
        self.assertIn("Listes de prix", result["links_html"])

    def test_sans_bareme_l_historique_d_une_cagnotte_reste_visible(self):
        result = self._message(None)
        self.assertIn("Aucun barème", result["message"])
        self.assertIn("45.125", result["message"])


class TestRevocationDuJeton(TestCase):
    def test_un_jeton_existant_ne_contourne_pas_un_acces_revoque(self):
        cache = Mock()
        cache.get_value.return_value = "CLIENT-DU-JETON"
        with patch.object(frappe, "cache", return_value=cache), \
                patch.object(R, "_is_fiche_client_allowed", return_value=False), \
                patch.object(journal, "tracer") as trace, \
                patch.object(R, "generate_ristourne_report") as rapport, \
                patch.object(R, "get_grouped_article_quantities_by_month") as quantites:
            self.assertEqual(R.check_token_validity("abc"), {"status": "expired"})
            for appel in (R.generate_ristourne_report_with_token, R.get_grouped_article_quantities_by_month_with_token):
                with self.assertRaises(frappe.PermissionError):
                    appel("abc")
        trace.assert_not_called()
        rapport.assert_not_called()
        quantites.assert_not_called()

    def test_les_reponses_valides_et_expirees_gardent_leur_contrat(self):
        with patch.object(R, "_client_de_la_fiche", return_value="A"):
            self.assertEqual(R.check_token_validity("abc"), {"status": "valid", "customer_name": "A"})
        with patch.object(R, "_client_de_la_fiche", side_effect=frappe.AuthenticationError):
            self.assertEqual(R.check_token_validity("abc"), {"status": "expired"})

    def test_les_actions_autorisees_restent_tracees_pour_le_client_du_jeton(self):
        with patch.object(R, "_client_de_la_fiche", return_value="A"), \
                patch.object(journal, "tracer") as trace, \
                patch.object(R, "generate_ristourne_report", return_value={"rapport": 1}) as rapport, \
                patch.object(R, "get_grouped_article_quantities_by_month", return_value={"familles": 1}) as quantites:
            self.assertEqual(R.generate_ristourne_report_with_token("abc"), {"rapport": 1})
            self.assertEqual(R.get_grouped_article_quantities_by_month_with_token("abc"), {"familles": 1})
        rapport.assert_called_once_with("A")
        quantites.assert_called_once_with("A")
        self.assertEqual([c.args for c in trace.call_args_list], [("A", journal.RAPPORT), ("A", journal.FAMILLES)])
