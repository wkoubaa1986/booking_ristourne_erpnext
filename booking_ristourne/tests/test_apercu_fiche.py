# -*- coding: utf-8 -*-
"""Aperçu de la fiche client par un employé, sans code SMS (24/12/2026).

Ce que ces tests gardent : le jeton d'aperçu n'est jamais une session de client (autre clé, lié au compte de
l'employé), le droit est celui de la fiche « Client » du bureau, et l'aperçu n'écrit rien dans le journal du client.
"""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

import frappe

from booking_ristourne import apercu_fiche, catalogue_client, journal, ristourne


class _Base(unittest.TestCase):
    def setUp(self):
        self.memoire = {}
        cache = MagicMock()
        cache.get_value.side_effect = lambda cle: self.memoire.get(cle)
        cache.set_value.side_effect = lambda cle, valeur, **k: self.memoire.__setitem__(cle, valeur)
        self._patch(patch.object(frappe, "cache", return_value=cache))
        self.cache = cache
        # Posés sur le vrai `frappe.local` puis remis tels quels : un autre fichier de tests peut l'avoir laissé
        # sans `flags` (patch(..., create=True) sur un Local ne restaure rien), et frappe.throw en a besoin.
        self.session = self._poser("session", frappe._dict(user="jamel@exemple.tn"))
        self.flags = self._poser("flags", frappe._dict())
        self.reponse = self._poser("response", frappe._dict())
        self._poser("message_log", [])
        self.db = self._poser("db", MagicMock())
        self.db.get_value.return_value = "System User"
        self.db.exists.return_value = True
        self.droit = self._patch(patch.object(frappe, "has_permission", return_value=True))

    def _poser(self, nom, valeur):
        absent = object()
        avant = getattr(frappe.local, nom, absent)
        setattr(frappe.local, nom, valeur)
        self.addCleanup(lambda: delattr(frappe.local, nom) if avant is absent else setattr(frappe.local, nom, avant))
        return valeur

    def _patch(self, p):
        self.addCleanup(p.stop)
        return p.start()


class TestOuvrirLApercu(_Base):
    def test_un_employe_qui_lit_la_fiche_obtient_un_jeton_d_une_heure_a_son_nom(self):
        apercu_fiche.ouvrir("CLIENT-A")
        lieu = self.reponse["location"]
        self.assertEqual(self.reponse["type"], "redirect")
        self.assertTrue(lieu.startswith("/fiche_client?token=apercu."))
        token = lieu.split("token=")[1]
        self.assertEqual(self.memoire, {"session_apercu_" + token: {"client": "CLIENT-A", "utilisateur": "jamel@exemple.tn"}})
        self.assertEqual(self.cache.set_value.call_args.kwargs, {"expires_in_sec": 3600})
        self.droit.assert_called_once_with("Customer", "read", doc="CLIENT-A", throw=True)

    def test_jamais_sans_connexion_ni_pour_un_compte_du_site(self):
        for utilisateur, type_compte in (("Guest", None), ("client@exemple.tn", "Website User")):
            self.session.user = utilisateur
            self.db.get_value.return_value = type_compte
            with self.assertRaises(frappe.PermissionError):
                apercu_fiche.ouvrir("CLIENT-A")
        self.assertEqual(self.memoire, {})
        self.assertNotIn(apercu_fiche.ouvrir, frappe.guest_methods)

    def test_le_droit_est_celui_de_la_fiche_du_bureau(self):
        """Un partenaire qui ne voit que ses clients n'ouvre pas l'aperçu d'un autre."""
        self.droit.side_effect = frappe.PermissionError
        with self.assertRaises(frappe.PermissionError):
            apercu_fiche.ouvrir("CLIENT-D-UN-AUTRE")
        self.assertEqual(self.memoire, {})

    def test_un_client_inconnu_ne_cree_rien(self):
        self.db.exists.return_value = False
        with self.assertRaises(frappe.DoesNotExistError):
            apercu_fiche.ouvrir("PERSONNE")
        self.assertEqual(self.memoire, {})


class TestLeJetonDApercu(_Base):
    def setUp(self):
        super().setUp()
        self.token = apercu_fiche.creer_jeton("CLIENT-A")

    def test_il_rend_le_client_a_l_employe_qui_l_a_ouvert_meme_acces_decoche(self):
        with patch.object(ristourne, "_is_fiche_client_allowed", return_value=False):
            self.assertEqual(catalogue_client._client_du_token(self.token), "CLIENT-A")
            self.assertEqual(ristourne.check_token_validity(self.token),
                             {"status": "valid", "customer_name": "CLIENT-A", "apercu": {"acces_client": False}})

    def test_il_ne_vaut_rien_pour_un_autre_compte_ni_sans_connexion(self):
        for autre in ("Guest", "autre@exemple.tn"):
            self.session.user = autre
            with self.assertRaises(frappe.AuthenticationError):
                catalogue_client._client_du_token(self.token)
            self.assertEqual(ristourne.check_token_validity(self.token), {"status": "expired"})
        self.assertEqual(self.flags, {})

    def test_il_n_est_pas_une_session_de_client(self):
        """Rien sous la clé des sessions de client ; et un préfixe ne suffit pas à fabriquer un aperçu."""
        self.assertFalse([cle for cle in self.memoire if cle.startswith("session_token_")])
        self.memoire["session_token_apercu.faux"] = "CLIENT-B"
        with self.assertRaises(frappe.AuthenticationError):
            catalogue_client._client_du_token("apercu.faux")

    def test_expire_il_ne_rend_plus_rien(self):
        self.memoire.clear()
        with self.assertRaises(frappe.AuthenticationError):
            catalogue_client._client_du_token(self.token)

    def test_l_apercu_n_ecrit_rien_dans_le_journal_du_client(self):
        with patch.object(frappe, "get_doc", side_effect=AssertionError("aucune trace pendant un aperçu")):
            catalogue_client._client_du_token(self.token)
            self.assertIsNone(journal.tracer("CLIENT-A", journal.CONNEXION))
            self.assertIsNone(journal.tracer("CLIENT-A", journal.RECHERCHE, "osmoseur"))


class TestLeClientNEstPasTouche(_Base):
    def test_la_session_d_un_client_garde_son_controle_et_ses_traces(self):
        self.memoire["session_token_abc"] = "CLIENT-A"
        self.session.user = "Guest"
        with patch.object(ristourne, "_is_fiche_client_allowed", return_value=True):
            self.assertEqual(catalogue_client._client_du_token("abc"), "CLIENT-A")
            self.assertEqual(ristourne.check_token_validity("abc"), {"status": "valid", "customer_name": "CLIENT-A"})
        self.assertIsNone(apercu_fiche.en_cours())
        ligne = MagicMock()
        ligne.name = "LOG-1"
        with patch.object(frappe, "get_doc", return_value=ligne), patch.object(frappe, "get_meta"):
            self.assertEqual(journal.tracer("CLIENT-A", journal.CONNEXION), "LOG-1")
        with patch.object(ristourne, "_is_fiche_client_allowed", return_value=False):
            with self.assertRaises(frappe.PermissionError):
                catalogue_client._client_du_token("abc")


if __name__ == "__main__":
    unittest.main()
