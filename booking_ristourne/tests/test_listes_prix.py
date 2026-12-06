# -*- coding: utf-8 -*-
"""Listes de prix : plus lisibles sans connexion (06/12/2026). Le client les ouvre depuis sa fiche (jeton), l'équipe
envoie un lien à clé ou un PDF ; l'API des prix et le script de nuit ne passent plus par un accès libre."""
from __future__ import annotations

import inspect
import json
import os
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import frappe

from booking_ristourne import catalogue_client, listes_prix as L, ristourne

NOM = "Liste Prix - Membranes RO - Compte Pro"
ICI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _parametres(lien: str) -> dict:
    return {k: v[0] for k, v in parse_qs(urlparse(lien).query).items()}


class TestCleDuLien(unittest.TestCase):
    def setUp(self):
        self.secret = patch.object(L, "_secret", return_value=b"secret-du-site")
        self.secret.start()
        self.addCleanup(self.secret.stop)

    def test_un_lien_frais_s_ouvre(self):
        with patch.object(frappe.utils, "get_url", side_effect=lambda u: "https://exemple.tn" + u):
            p = _parametres(L.lien_a_envoyer(NOM, aujourdhui="2026-12-06"))
        self.assertEqual(p["name"], NOM)
        self.assertEqual(p["exp"], "2027-03-06")                                  # 90 jours
        self.assertEqual(len(p["cle"]), 32)
        self.assertTrue(L.cle_valide(p["name"], p["exp"], p["cle"], aujourdhui="2026-12-06"))
        self.assertTrue(L.cle_valide(p["name"], p["exp"], p["cle"], aujourdhui="2027-03-06"))    # dernier jour compris

    def test_ce_qui_ne_s_ouvre_pas(self):
        with patch.object(frappe.utils, "get_url", side_effect=lambda u: u):
            p = _parametres(L.lien_a_envoyer(NOM, aujourdhui="2026-12-06"))
        jour = "2026-12-07"
        self.assertFalse(L.cle_valide(p["name"], p["exp"], p["cle"], aujourdhui="2027-03-07"))             # date passée
        self.assertFalse(L.cle_valide("Liste Prix - Membranes RO - Technicien", p["exp"], p["cle"], aujourdhui=jour))  # autre liste
        self.assertFalse(L.cle_valide(p["name"], "2030-01-01", p["cle"], aujourdhui=jour))                 # date allongée à la main
        self.assertFalse(L.cle_valide(p["name"], p["exp"], p["cle"][:-1] + ("0" if p["cle"][-1] != "0" else "1"), aujourdhui=jour))
        for vide in (None, "", "abc"):
            self.assertFalse(L.cle_valide(p["name"], p["exp"], vide, aujourdhui=jour))
        self.assertFalse(L.cle_valide(p["name"], "pas-une-date", p["cle"], aujourdhui=jour))
        self.assertFalse(L.cle_valide(None, p["exp"], p["cle"], aujourdhui=jour))

    def test_un_autre_site_ne_fabrique_pas_nos_cles(self):
        with patch.object(frappe.utils, "get_url", side_effect=lambda u: u):
            p = _parametres(L.lien_a_envoyer(NOM, aujourdhui="2026-12-06"))
        with patch.object(L, "_secret", return_value=b"autre-secret"):
            self.assertFalse(L.cle_valide(p["name"], p["exp"], p["cle"], aujourdhui="2026-12-06"))

    def test_pdf_et_presentation(self):
        with patch.object(frappe.utils, "get_url", side_effect=lambda u: u):
            p = _parametres(L.lien_a_envoyer(NOM, pdf=True, format_impression="Liste prix client", entete=False))
            q = _parametres(L.lien_a_envoyer(NOM, format_impression="N'importe quel format"))
        self.assertEqual((p["pdf"], p["format"], p["entete"]), ("1", "Liste prix client", "0"))
        self.assertNotIn("format", q)                                              # seuls nos deux formats passent
        self.assertNotIn("pdf", q)


class TestCeQueVoitLeClient(unittest.TestCase):
    def _visible(self, liste, liste_du_client="Technicien"):
        with patch.object(frappe.db, "get_value", return_value=frappe._dict(liste) if liste else None), \
                patch.object(catalogue_client, "liste_de_prix_du_client", return_value=liste_du_client):
            return L.visible_par_le_client("CLIENT", NOM)

    def test_sa_liste_et_la_liste_publique(self):
        self.assertTrue(self._visible({"custom_client": None, "liste_des_prix": "Technicien", "docstatus": 1}))
        self.assertTrue(self._visible({"custom_client": None, "liste_des_prix": "Vente standard", "docstatus": 1}))

    def test_jamais_le_tarif_d_un_autre(self):
        self.assertFalse(self._visible({"custom_client": None, "liste_des_prix": "Compte Pro", "docstatus": 1}))
        self.assertFalse(self._visible({"custom_client": "AUTRE", "liste_des_prix": "Technicien", "docstatus": 1}))
        self.assertFalse(self._visible({"custom_client": "AUTRE", "liste_des_prix": "Vente standard", "docstatus": 1}))

    def test_une_liste_faite_pour_lui(self):
        self.assertTrue(self._visible({"custom_client": "CLIENT", "liste_des_prix": "Compte Pro", "docstatus": 1}))

    def test_ni_brouillon_ni_liste_inconnue(self):
        self.assertFalse(self._visible({"custom_client": "CLIENT", "liste_des_prix": "Technicien", "docstatus": 0}))
        self.assertFalse(self._visible(None))


class TestOuvrir(unittest.TestCase):
    def test_sans_jeton_ni_cle_un_invite_est_refuse(self):
        avant = frappe.session.user
        frappe.set_user("Guest")
        try:
            with patch.object(L, "imprimer", side_effect=AssertionError("rien ne s'imprime")):
                with self.assertRaises(frappe.PermissionError):
                    L.ouvrir(name=NOM)
        finally:
            frappe.set_user(avant)

    def test_une_mauvaise_cle_est_refusee(self):
        with patch.object(L, "imprimer", side_effect=AssertionError("rien ne s'imprime")):
            with self.assertRaises(frappe.PermissionError):
                L.ouvrir(name=NOM, exp="2099-01-01", cle="0" * 32)

    def test_le_jeton_ne_donne_pas_la_liste_d_un_autre(self):
        with patch.object(catalogue_client, "_client_du_token", return_value="CLIENT"), \
                patch.object(L, "visible_par_le_client", return_value=False), \
                patch.object(L, "imprimer", side_effect=AssertionError("rien ne s'imprime")):
            with self.assertRaises(frappe.DoesNotExistError):
                L.ouvrir(token="jeton", name=NOM)

    def test_le_droit_d_imprimer_est_rendu_apres(self):
        avant = frappe.flags.ignore_print_permissions
        with patch.object(frappe, "get_print", side_effect=RuntimeError("panne")):
            with self.assertRaises(RuntimeError):
                L.imprimer(NOM)
        self.assertEqual(frappe.flags.ignore_print_permissions, avant)


class TestPlusRienDOuvert(unittest.TestCase):
    def test_la_fiche_ne_donne_plus_de_lien_printview(self):
        source = inspect.getsource(ristourne.get_info_message)
        self.assertFalse("/printview?" in source, "la fiche donne encore un lien /printview")
        self.assertIn("listes_prix.lien_fiche(token, docname)", source)

    def test_le_pdf_des_listes_du_client_passe_par_le_meme_chemin(self):
        self.assertIn("listes_prix.imprimer(", inspect.getsource(catalogue_client.telecharger_liste_prix))

    def test_l_api_des_prix_et_le_script_de_nuit(self):
        with open(os.path.join(ICI, "fixtures", "server_script.json"), encoding="utf-8") as f:
            scripts = {s["name"]: s for s in json.load(f)}
        self.assertEqual(scripts["gener liste prix"]["allow_guest"], 0)
        nuit = scripts["Génération liste des prix"]["script"]
        self.assertNotIn("make_get_request", nuit)                                 # plus de requête web anonyme
        self.assertIn('run_script(\n                "gener liste prix",', nuit)

    def test_le_patch_retire_l_invite_et_desactive_le_catalogue(self):
        from booking_ristourne.patches import fermer_listes_prix_et_catalogue_pos as P

        with open(os.path.join(ICI, "patches.txt"), encoding="utf-8") as f:
            self.assertIn("booking_ristourne.patches.fermer_listes_prix_et_catalogue_pos", f.read())
        self.assertEqual((P.DOCTYPE, P.UTILISATEUR), ("Liste prix documents", "catalogue.pos@aquaworld.com"))
        with patch.object(frappe.db, "exists", return_value=True), patch.object(frappe.db, "get_value", return_value=1), \
                patch.object(frappe.db, "set_value") as ecrit, patch.object(frappe.db, "delete"), \
                patch("frappe.sessions.clear_sessions") as ferme, patch.object(frappe, "clear_cache"):
            self.assertTrue(P.desactiver_catalogue())
        ecrit.assert_called_once_with("User", P.UTILISATEUR, "enabled", 0)
        ferme.assert_called_once_with(user=P.UTILISATEUR, force=True)


if __name__ == "__main__":
    unittest.main()
