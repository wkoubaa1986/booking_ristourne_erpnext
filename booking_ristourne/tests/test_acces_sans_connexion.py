# -*- coding: utf-8 -*-
"""Ce qui répond sans connexion (06/12/2026).

Avant cette date, plusieurs fonctions étaient ouvertes à n'importe qui sur Internet : création des ristournes de
l'année (avec envoi des SMS), téléphones d'un client à partir de son nom, situation de ristourne d'un client, PDF de
n'importe quelle liste de prix, et une session du bureau offerte à tout client connecté à sa fiche.

La règle : une fonction ouverte sans connexion ne sert que la connexion par SMS, ou ne reçoit que le JETON de la
fiche — jamais un nom de client. Toute nouvelle fonction ouverte doit être ajoutée ici, en connaissance de cause.
"""
from __future__ import annotations

import inspect
import os
import unittest
from unittest.mock import patch

import frappe

from booking_ristourne import catalogue_client, jobs, listes_prix, projets, ristourne, sales_order

CONNEXION = {"send_login_code", "verify_login_code"}
PAR_JETON = {
    "ristourne": {"check_token_validity", "generate_ristourne_report_with_token",
                  "get_grouped_article_quantities_by_month_with_token", "log_customer_login", "get_info_message"},
    "catalogue_client": {"rechercher_articles", "rechercher_par_photo", "apercu_site", "familles_articles",
                         "creer_liste_prix", "mes_listes_prix", "telecharger_liste_prix"},
    # une liste de prix : par le jeton de la fiche, ou par la clé d'un lien envoyé par l'équipe (listes_prix.py)
    "listes_prix": {"ouvrir"},
    "sales_order": set(),
    # cagnotte « Projets » : le relevé du pro dans sa fiche (20/12/2026)
    "projets": {"releve_fiche"},
}


def _ouvertes(module) -> set[str]:
    return {nom for nom, f in vars(module).items()
            if inspect.isfunction(f) and f.__module__ == module.__name__ and f in frappe.guest_methods}


class TestCeQuiRepondSansConnexion(unittest.TestCase):
    def test_la_liste_exacte_des_fonctions_ouvertes(self):
        self.assertEqual(_ouvertes(ristourne), CONNEXION | PAR_JETON["ristourne"])
        self.assertEqual(_ouvertes(catalogue_client), PAR_JETON["catalogue_client"])
        self.assertEqual(_ouvertes(listes_prix), PAR_JETON["listes_prix"])
        self.assertEqual(_ouvertes(sales_order), set())
        self.assertEqual(_ouvertes(projets), PAR_JETON["projets"])

    def test_hors_connexion_elles_ne_recoivent_que_le_jeton(self):
        for module, noms in ((ristourne, PAR_JETON["ristourne"]), (catalogue_client, PAR_JETON["catalogue_client"]),
                             (listes_prix, PAR_JETON["listes_prix"]), (projets, PAR_JETON["projets"])):
            for nom in noms:
                parametres = list(inspect.signature(getattr(module, nom)).parameters)
                self.assertEqual(parametres[0], "token", nom)
                for interdit in ("customer", "customer_name", "client"):
                    self.assertNotIn(interdit, parametres, nom)

    def test_les_fonctions_fermees(self):
        self.assertFalse(hasattr(ristourne, "get_catalogue_sid"))               # session du bureau pour un client : retirée
        self.assertNotIn(ristourne._customer_phones, frappe.whitelisted)        # téléphones d'un client : interne
        for f in (ristourne.generate_active_ristournes_from_previous, ristourne.download_price_list_pdf,
                  ristourne.get_pos_profile_for_customer, ristourne.ensure_pos_opening_entry,
                  sales_order.get_available_for_sales_order):
            self.assertIn(f, frappe.whitelisted)                                 # utilisateurs connectés…
            self.assertNotIn(f, frappe.guest_methods, f.__name__)                # … seulement


class TestRistournesDeLAnnee(unittest.TestCase):
    def test_par_le_web_la_direction_seulement(self):
        with patch.object(frappe, "only_for", side_effect=frappe.PermissionError) as garde, \
                patch.object(ristourne, "_generer_ristournes_actives", side_effect=AssertionError("rien ne se crée")):
            with self.assertRaises(frappe.PermissionError):
                ristourne.generate_active_ristournes_from_previous(year=2027)
        garde.assert_called_once_with("System Manager")

    def test_le_zero_du_web_n_est_pas_un_essai(self):
        """Par le web tout arrive en texte : « 0 » ne doit pas être lu comme « essai à blanc »."""
        with patch.object(frappe, "only_for"), patch.object(ristourne, "_generer_ristournes_actives", return_value={}) as f:
            ristourne.generate_active_ristournes_from_previous(year="2027", dry_run="0")
        f.assert_called_once_with(year=2027, scope="customer", dry_run=0, customer=None)

    def test_la_tache_du_premier_janvier_ne_depend_pas_de_la_garde(self):
        source = inspect.getsource(jobs.yearly_generate_ristournes_job)
        self.assertIn("_generer_ristournes_actives(", source)
        self.assertNotIn("generate_active_ristournes_from_previous", source)
        self.assertNotIn("only_for", inspect.getsource(ristourne._generer_ristournes_actives))


class TestFicheParJeton(unittest.TestCase):
    def test_sans_jeton_rien(self):
        from booking_ristourne import journal

        with patch.object(journal, "tracer", side_effect=AssertionError("aucune trace")), \
                patch.object(frappe, "get_doc", side_effect=AssertionError("aucune fiche lue")):
            for appel in (ristourne.log_customer_login, ristourne.get_info_message):
                for jeton in (None, "", "jeton-inconnu"):
                    with self.assertRaises(frappe.AuthenticationError):
                        appel(jeton)

    def test_la_connexion_est_tracee_pour_le_client_du_jeton(self):
        from booking_ristourne import journal

        with patch.object(ristourne, "_client_de_la_fiche", return_value="CLIENT-DU-JETON") as jeton, \
                patch.object(journal, "tracer") as trace, patch.object(frappe.db, "commit"):
            ristourne.log_customer_login("abc")
        jeton.assert_called_once_with("abc")
        trace.assert_called_once_with("CLIENT-DU-JETON", journal.CONNEXION)

    def test_la_page_n_envoie_plus_le_nom_du_client(self):
        chemin = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "www", "fiche_client.html")
        with open(chemin, encoding="utf-8") as f:
            page = f.read()
        self.assertNotIn("customer_name=", page)
        self.assertIn("get_info_message?token=", page)
        self.assertIn("log_customer_login?token=", page)


class TestFreinDesCodes(unittest.TestCase):
    def test_cinq_codes_par_quart_d_heure(self):
        memoire = {}
        cache = type("Cache", (), {"get_value": lambda self, c: memoire.get(c),
                                   "set_value": lambda self, c, v, expires_in_sec=None: memoire.update({c: v})})()
        with patch.object(frappe, "cache", return_value=cache):
            self.assertEqual([ristourne._trop_de_codes("98000000") for _ in range(ristourne.CODES_MAX + 2)],
                             [False] * ristourne.CODES_MAX + [True, True])
            self.assertFalse(ristourne._trop_de_codes("22000000"))               # un autre numéro n'est pas freiné

    def test_le_frein_passe_avant_l_envoi(self):
        source = inspect.getsource(ristourne.send_login_code)
        self.assertLess(source.index("_trop_de_codes(phone_number)"), source.index("random.randint"))
        self.assertNotIn("code={code} sms=", source)                             # le code ne va pas dans le journal


if __name__ == "__main__":
    unittest.main()
