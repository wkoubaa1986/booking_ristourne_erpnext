# -*- coding: utf-8 -*-
"""Comptes liés pour la ristourne (06/12/2026) — booking_ristourne.comptes_lies.

Sa demande : « grouper plusieurs comptes au même calcul de ristourne, ils ont plusieurs entités », « ajouter des
liaisons sur les clients, le calcul devient la somme, et la valeur accordée s'enlève par rapport à leur utilisation ».
"""
from __future__ import annotations

import inspect
import json
import os
import unittest
from unittest.mock import MagicMock, patch

import frappe

from booking_ristourne import comptes_lies as L
from booking_ristourne import reglage_ristournes as G
from booking_ristourne import ristourne as R
from booking_ristourne import sales_order as S

ICI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestQuiEstCompteAvecQui(unittest.TestCase):
    def test_avant_la_migration_personne_n_est_lie(self):
        with patch.object(L, "_pret", return_value=False), \
                patch.object(frappe.db, "get_value", side_effect=AssertionError("rien n'est lu")):
            self.assertEqual(L.principal("A"), "A")
            self.assertEqual(L.membres("A"), ["A"])
            self.assertEqual(L.carte(), {})
            self.assertEqual(L.familles(), {})

    def test_sans_liaison_le_client_lui_meme(self):
        with patch.object(L, "_pret", return_value=True), patch.object(frappe.db, "get_value", return_value=None), \
                patch.object(frappe, "get_all", return_value=[]):
            self.assertEqual(L.principal("A"), "A")
            self.assertEqual(L.membres("A"), ["A"])

    def test_le_principal_en_premier(self):
        with patch.object(L, "_pret", return_value=True), patch.object(frappe.db, "get_value", return_value="CHEF"), \
                patch.object(frappe, "get_all", return_value=["Z", "B"]) as lus:
            self.assertEqual(L.membres("B"), ["CHEF", "B", "Z"])
        self.assertEqual(lus.call_args.kwargs["filters"][L.CHAMP], "CHEF")

    def test_les_familles(self):
        with patch.object(L, "carte", return_value={"B": "A", "C": "A", "Y": "X"}):
            self.assertEqual(L.familles(), {"A": ["B", "C"], "X": ["Y"]})


class TestUnSeulNiveau(unittest.TestCase):
    def _controle(self, compte, cible, plus_haut=None, a_des_lies=False):
        with patch.object(frappe.db, "get_value", return_value=plus_haut), \
                patch.object(frappe.db, "exists", return_value=a_des_lies), \
                patch.object(frappe, "throw", side_effect=frappe.ValidationError):
            L.controler(compte, cible)

    def test_une_liaison_simple_passe(self):
        self._controle("B", "A")
        self._controle("B", None)                                               # champ vide : rien à contrôler

    def test_pas_avec_lui_meme(self):
        with self.assertRaises(frappe.ValidationError):
            self._controle("A", "A")

    def test_pas_vers_un_compte_deja_lie(self):
        with self.assertRaises(frappe.ValidationError):
            self._controle("C", "B", plus_haut="A")

    def test_un_principal_ne_se_lie_pas(self):
        with self.assertRaises(frappe.ValidationError):
            self._controle("A", "X", a_des_lies=True)

    def test_la_fiche_client_est_controlee(self):
        hooks = frappe.get_hooks("doc_events", app_name="booking_ristourne")
        self.assertIn("booking_ristourne.comptes_lies.valider_client", hooks["Customer"]["validate"])
        self.assertIn("booking_ristourne.sales_order.on_sales_order_submit", hooks["Sales Order"]["on_submit"])   # l'autre reste


class TestLeCalculDevientLaSomme(unittest.TestCase):
    def test_les_bons_de_livraison_de_tous_les_comptes(self):
        with patch.object(L, "membres", return_value=["A", "B"]), patch.object(frappe.db, "sql", return_value=[]) as sql:
            R.get_delivery_notes_in_ristourne_period("B", "2026-01-01", "2026-12-31")
        requete, valeurs = sql.call_args.args[0], sql.call_args.args[1]
        self.assertIn("customer IN %s", requete)
        self.assertEqual(valeurs[0], ("A", "B"))

    def test_le_bareme_est_celui_du_compte_principal(self):
        source = inspect.getsource(R.find_applicable_ristourne)
        self.assertLess(source.index("customer = comptes_lies.principal(customer)"), source.index('"customer_group"'))

    def test_le_premier_janvier_une_seule_cagnotte(self):
        """Le compte lié est passé : ses achats sont déjà dans le calcul du principal."""
        with patch.object(L, "carte", return_value={"B": "A"}), patch.object(R, "iter_customers", return_value=iter(["A", "B"])), \
                patch.object(R, "_normalize_customers_arg", return_value=None), patch.object(R, "_get_default_company", return_value=None), \
                patch.object(R, "_sms_otp_enabled", return_value=False), patch.object(frappe.db, "commit"), \
                patch.object(R, "generate_ristourne_report", return_value={"paliers": [{"x": 1}], "mode": None}), \
                patch.object(frappe, "get_attr", return_value=lambda c, on_date=None: {"paliers": [{"x": 1}], "mode": None}), \
                patch.object(R, "_compute_prev_year_amount", return_value=(2750.0, [])), \
                patch.object(R, "_already_exists_active_for_year", return_value=False):
            r = R._generer_ristournes_actives(year=2027, dry_run=1)
        self.assertEqual([(d["customer"], d["action"], d.get("reason")) for d in r["details"]],
                         [("A", "would_create_active", None), ("B", "skip", "compte_lie")])

    def test_la_fiche_dit_avec_qui(self):
        self.assertIn('"comptes_lies": _autres_comptes(customer)', inspect.getsource(R.generate_ristourne_report))
        with open(os.path.join(ICI, "www", "fiche_client.html"), encoding="utf-8") as f:
            page = f.read()
        self.assertEqual(page.count("noteComptesLies(r)"), 4)                    # fonction ; trois modes de barème, achats individuels séparés
        self.assertIn("p.textContent = 'Vos achats sont additionnés avec ceux de : '", page)   # des noms : jamais en HTML brut


class TestUneCagnotteCommune(unittest.TestCase):
    def test_seul_rien_ne_change(self):
        ligne = {"name": "RA-1", "customer": "A", "annual_amount": 600.0, "valid_from": "2026-01-01"}
        with patch.object(L, "membres", return_value=["A"]), patch.object(S, "_get_active_fields", return_value=["name"]), \
                patch.object(frappe, "get_all", return_value=[ligne]) as lus:
            self.assertIs(S._find_active_n1("A", "2026-12-06"), ligne)
        self.assertEqual(lus.call_args.kwargs["limit_page_length"], 1)
        self.assertEqual(lus.call_args.kwargs["filters"]["customer"], ["in", ["A"]])

    def test_les_cagnottes_des_comptes_s_additionnent(self):
        lignes = [{"name": "RA-B", "customer": "B", "annual_amount": 100.0, "valid_from": "2026-03-01", "company": "S"},
                  {"name": "RA-A", "customer": "A", "annual_amount": 500.0, "valid_from": "2026-01-01", "company": "S"}]
        with patch.object(L, "membres", return_value=["A", "B"]), patch.object(S, "_get_active_fields", return_value=["name"]), \
                patch.object(frappe, "get_all", return_value=lignes):
            commune = S._find_active_n1("B", "2026-12-06")
        self.assertEqual((commune["name"], commune["customer"], commune[S.ACTIVE_TOTAL_FIELD], commune["valid_from"]),
                         ("RA-A", "A", 600.0, "2026-01-01"))
        self.assertEqual(lignes[1]["annual_amount"], 500.0)                       # la ligne lue n'est pas modifiée

    def test_chaque_remise_baisse_la_cagnotte_de_tous(self):
        with patch.object(L, "membres", return_value=["A", "B"]), patch.object(frappe.db, "sql", return_value=[[150.0]]) as sql:
            self.assertEqual(S._sum_used_for_window("B", None, "2026-01-01", "2026-12-06"), 150.0)
        self.assertIn("customer IN %s", sql.call_args.args[0])
        self.assertEqual(sql.call_args.args[1][0], ("A", "B"))

    def test_la_situation_sur_la_fiche_du_client(self):
        source = inspect.getsource(R.get_customer_ristourne_status)
        self.assertEqual(source.count('"customer": ["in", comptes]'), 2)          # la cagnotte et les remises
        self.assertIn('annual_amount = sum(flt(a.get("annual_amount") or 0) for a in active_rows)', source)


class TestLaPage(unittest.TestCase):
    def test_lier_et_delier_direction_seulement(self):
        with patch.object(frappe, "only_for", side_effect=frappe.PermissionError) as garde, \
                patch.object(frappe.db, "set_value", side_effect=AssertionError("rien n'est écrit")):
            for appel in (lambda: G.lier("A", "B"), lambda: G.delier("B")):
                with self.assertRaises(frappe.PermissionError):
                    appel()
        self.assertEqual([a.args for a in garde.call_args_list], [(G.ECRITURE,)] * 2)
        for f in (G.lier, G.delier):
            self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[f], ["POST"], f.__name__)
            self.assertNotIn(f, frappe.guest_methods)

    def test_lier_controle_puis_n_ecrit_que_la_liaison(self):
        fiche = MagicMock()
        with patch.object(frappe, "only_for"), patch.object(frappe.db, "exists", return_value=True), \
                patch.object(L, "controler") as controle, patch.object(frappe.db, "set_value") as ecrit, \
                patch.object(frappe, "get_doc", return_value=fiche):
            self.assertEqual(G.lier(" A ", "B"), {"principal": "A", "compte": "B"})
        controle.assert_called_once_with("B", "A")
        ecrit.assert_called_once_with("Customer", "B", L.CHAMP, "A")
        fiche.save.assert_not_called()                                            # les autres contrôles de la fiche n'ont rien à voir

    def test_une_ligne_par_compte_principal(self):
        gains = inspect.getsource(G._gains)
        self.assertIn("clients = [c for c in clients if c.name not in lies]", gains)
        self.assertIn("chef = lies.get(client, client)", gains)
        cagnottes = inspect.getsource(G._cagnottes)
        self.assertIn("chef = lies.get(a.customer, a.customer)", cagnottes)
        self.assertIn("chef = lies.get(u.customer, u.customer)", cagnottes)

    def test_l_ecran(self):
        with open(os.path.join(ICI, "booking_ristourne", "page", "ristournes", "ristournes.js"), encoding="utf-8") as f:
            js = f.read()
        for attendu in ("<h3>Comptes liés</h3>", "rs-lier", "rs-delier", 'RS_API + ".lier"', 'RS_API + ".delier"', "rs_lies(g.comptes)", "rs_lies(c.comptes)"):
            self.assertIn(attendu, js)

    def test_le_champ_de_la_fiche_client(self):
        with open(os.path.join(ICI, "fixtures", "custom_field.json"), encoding="utf-8") as f:
            champ = next(c for c in json.load(f) if c["name"] == "Customer-" + L.CHAMP)
        self.assertEqual((champ["fieldtype"], champ["options"], champ["dt"]), ("Link", "Customer", "Customer"))
        self.assertEqual((champ["search_index"], champ["no_copy"], champ["ignore_user_permissions"]), (1, 1, 1))


if __name__ == "__main__":
    unittest.main()
