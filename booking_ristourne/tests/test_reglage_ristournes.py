# -*- coding: utf-8 -*-
"""Page « Ristournes » (06/12/2026) : barèmes par année, calcul par tranches, garde des écritures — et le choix du
barème SELON LA DATE (avant, le dernier modifié gagnait : créer le barème 2027 en décembre aurait faussé 2026)."""
from __future__ import annotations

import datetime
import inspect
import json
import os
import unittest
from unittest.mock import patch

import frappe

from booking_ristourne import jobs, reglage_ristournes as G, ristourne as R

TECHNICIEN = [{"min": 0.0, "max": 3000.0, "taux": 0.0}, {"min": 3000.0, "max": 10000.0, "taux": 5.0},
              {"min": 10000.0, "max": 20000.0, "taux": 7.5}, {"min": 20000.0, "max": None, "taux": 10.0}]


def _bareme(nom, de, a):
    return frappe._dict({"name": nom, "valable_de": de, "valable_jusquà": a})


class TestChoixDuBaremeSelonLaDate(unittest.TestCase):
    B25, B26, B27 = (_bareme("2025", "2025-01-01", "2025-12-31"), _bareme("2026", "2026-01-01", "2026-12-31"),
                     _bareme("2027", "2027-01-01", "2027-12-31"))

    def test_celui_qui_couvre_la_date(self):
        tous = [self.B27, self.B25, self.B26]
        self.assertEqual(R.choisir_bareme(tous, "2026-12-06").name, "2026")       # décembre 2026, le 2027 déjà créé
        self.assertEqual(R.choisir_bareme(tous, "2027-01-01").name, "2027")
        self.assertEqual(R.choisir_bareme(tous, "2026-12-31").name, "2026")       # le calcul du 1er janvier, pour N-1

    def test_une_annee_sans_bareme_garde_le_precedent(self):
        self.assertEqual(R.choisir_bareme([self.B25, self.B26], "2027-02-01").name, "2026")

    def test_avant_tout_bareme_ou_sans_bareme(self):
        self.assertEqual(R.choisir_bareme([self.B26, self.B27], "2024-06-01").name, "2027")
        self.assertIsNone(R.choisir_bareme([], "2026-01-01"))

    def test_le_calcul_du_premier_janvier_prend_le_bareme_de_l_annee_ecoulee(self):
        source = inspect.getsource(R._generer_ristournes_actives)
        self.assertIn("gen_report(cust, on_date=_y_bounds(prev_year)[1])", source)
        self.assertIn("find_applicable_ristourne(customer, on_date)", inspect.getsource(R.generate_ristourne_report))
        self.assertIn("_generer_ristournes_actives(", inspect.getsource(jobs.yearly_generate_ristournes_job))

    def test_le_bareme_d_un_client_ne_sert_pas_a_tout_son_groupe(self):
        self.assertIn('"client": ["is", "not set"]', inspect.getsource(R.find_applicable_ristourne))


class TestCalculParTranches(unittest.TestCase):
    def test_douze_mille_dinars_de_technicien(self):
        """L'exemple donné au gérant : on lit « 7,5 % », on attend 900 DT ; le calcul par tranches donne 500 DT."""
        c = G.calcul(12000, TECHNICIEN)
        self.assertEqual((c["ristourne"], c["taux_effectif"], c["taux_tranche"]), (500.0, 4.17, 7.5))
        self.assertEqual((c["manque"], c["taux_suivant"]), (8000.0, 10.0))

    def test_sous_le_premier_seuil(self):
        c = G.calcul(694, TECHNICIEN)
        self.assertEqual((c["ristourne"], c["taux_tranche"], c["manque"], c["taux_suivant"]), (0.0, 0.0, 2306.0, 5.0))

    def test_derniere_tranche(self):
        c = G.calcul(25000, TECHNICIEN)
        self.assertEqual(c["ristourne"], 350 + 750 + 500)
        self.assertIsNone(c["manque"])

    def test_un_total_negatif_ne_donne_rien(self):
        self.assertEqual(G.calcul(-500, TECHNICIEN)["ristourne"], 0.0)

    def test_le_meme_calcul_que_la_fiche_du_client(self):
        montant, _ = R.calculate_cumulative_ristourne(12000, G._lignes(TECHNICIEN))
        self.assertEqual(montant, 500.0)


class TestTauxSurToutLeMontant(unittest.TestCase):
    """06/12/2026 : « un barème spécifique pour un client, par exemple 5 % sur tous ses achats HT de l'année s'il a
    dépassé un montant » — un mode du barème ; le calcul par tranches reste celui par défaut."""
    CLIENT = [{"min": 0.0, "max": 20000.0, "taux": 0.0}, {"min": 20000.0, "max": None, "taux": 5.0}]

    def test_cinq_pour_cent_sur_tout_des_le_seuil(self):
        self.assertEqual(G.calcul(19999, self.CLIENT, R.MODE_TOUT)["ristourne"], 0.0)
        self.assertEqual(G.calcul(20000, self.CLIENT, R.MODE_TOUT)["ristourne"], 1000.0)
        c = G.calcul(52182.734, self.CLIENT, R.MODE_TOUT)
        self.assertEqual((c["ristourne"], c["taux_effectif"]), (2609.137, 5.0))
        self.assertEqual(G.calcul(52182.734, self.CLIENT, R.MODE_TRANCHES)["ristourne"], 1609.137)      # seulement ce qui dépasse

    def test_le_technicien_qui_lit_sept_et_demi_pour_cent(self):
        self.assertEqual(G.calcul(12000, TECHNICIEN, R.MODE_TOUT)["ristourne"], 900.0)
        self.assertEqual(G.calcul(12000, TECHNICIEN, R.MODE_TOUT)["manque"], 8000.0)

    def test_par_defaut_rien_ne_change(self):
        for mode in (None, "", "n'importe quoi", R.MODE_TRANCHES):
            self.assertEqual(G.calcul(12000, TECHNICIEN, mode)["ristourne"], 500.0, mode)
        self.assertEqual(R.calculate_cumulative_ristourne(12000, G._lignes(TECHNICIEN))[0], 500.0)

    def test_le_detail_garde_la_meme_forme_pour_la_fiche_du_client(self):
        montant, detail = R.calculate_cumulative_ristourne(30000, G._lignes(self.CLIENT), R.MODE_TOUT)
        self.assertEqual(montant, 1500.0)
        self.assertEqual([(d["palier_minimum"], d["palier_maximum"], d["pourcentage"], d["montant_applique_ht"], d["montant_ristourne"])
                          for d in detail], [(0.0, 20000.0, 0.0, 0, 0.0), (20000.0, float(G.MAX_ENREGISTRE), 5.0, 30000.0, 1500.0)])
        self.assertEqual(R.calculate_cumulative_ristourne(-10, G._lignes(self.CLIENT), R.MODE_TOUT)[0], 0.0)

    def test_le_mode_suit_partout(self):
        self.assertIn('calculate_cumulative_ristourne(total_ht, paliers, mode)', inspect.getsource(R.generate_ristourne_report))
        self.assertIn('_compute_prev_year_amount(cust, prev_year, paliers, report.get("mode"))', inspect.getsource(R._generer_ristournes_actives))
        self.assertIn("doc.mode_de_calcul = b[\"mode\"]", inspect.getsource(G.reconduire))
        self.assertIn("mode", inspect.signature(G.enregistrer).parameters)
        self.assertIn("mode", inspect.signature(G.creer).parameters)

    def test_la_fiche_du_client_dit_la_regle(self):
        """« la ristourne sur global à partir d'un seuil, j'arrive pas à la voir » (06/12/2026) : la fiche montrait un
        tableau par tranches avec un maximum de 100000000000.00. Elle dit maintenant la règle, où en est le client,
        ce qui lui manque et ce qu'il gagnera."""
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "www", "fiche_client.html"), encoding="utf-8") as f:
            page = f.read()
        self.assertIn("function ristourneSurTout(r) {", page)
        self.assertIn("r.has_ristourne && r.mode === 'Sur tout le montant'", page)
        self.assertIn("sur tous vos achats HT de l’année", page)
        self.assertIn("p.palier_maximum < 9999999 ? p.palier_maximum.toFixed(2) : 'et plus'", page)   # jamais le grand nombre

    def test_le_champ_du_bareme(self):
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fixtures", "doctype.json"), encoding="utf-8") as f:
            bareme = [d for d in json.load(f) if d["name"] == "Ristourne"][0]
        champ = [c for c in bareme["fields"] if c["fieldname"] == "mode_de_calcul"][0]
        self.assertEqual(champ["options"].split("\n"), [R.MODE_TRANCHES, R.MODE_TOUT])
        self.assertEqual(champ["default"], R.MODE_TRANCHES)
        self.assertEqual([c["idx"] for c in bareme["fields"]], list(range(1, len(bareme["fields"]) + 1)))


class TestTranches(unittest.TestCase):
    def test_lecture_des_lignes_enregistrees(self):
        lignes = [{"montant_ht_minimum": "3000", "montant_ht_maximum": "10000", "pourcentage_de_réduction": 5.0},
                  {"montant_ht_minimum": "0", "montant_ht_maximum": "3000", "pourcentage_de_réduction": 0.0},
                  {"montant_ht_minimum": "10000", "montant_ht_maximum": "10000000", "pourcentage_de_réduction": 7.5}]
        self.assertEqual(G.lire_paliers(lignes), [{"min": 0.0, "max": 3000.0, "taux": 0.0}, {"min": 3000.0, "max": 10000.0, "taux": 5.0},
                                                  {"min": 10000.0, "max": None, "taux": 7.5}])          # 10 000 000 = « et plus »

    def test_ecriture_puis_relecture(self):
        lignes = G._lignes(TECHNICIEN)
        self.assertEqual(lignes[-1]["montant_ht_maximum"], G.MAX_ENREGISTRE)
        self.assertEqual(lignes[0], {"montant_ht_minimum": "0", "montant_ht_maximum": "3000", "pourcentage_de_réduction": 0.0})
        self.assertEqual(G.lire_paliers(lignes), TECHNICIEN)

    def test_tranches_valides(self):
        self.assertEqual(G.valider_paliers(json.dumps(TECHNICIEN)), TECHNICIEN)
        self.assertEqual(G.valider_paliers([{"min": 0, "max": "", "taux": 2}]), [{"min": 0.0, "max": None, "taux": 2.0}])

    def test_tranches_refusees(self):
        for mauvais in ([], [{"min": 10, "max": None, "taux": 1}],
                        [{"min": 0, "max": 100, "taux": 1}, {"min": 200, "max": None, "taux": 2}],      # trou
                        [{"min": 0, "max": 300, "taux": 1}, {"min": 200, "max": None, "taux": 2}],      # chevauchement
                        [{"min": 0, "max": 100, "taux": 1}],                                            # pas de « et plus »
                        [{"min": 0, "max": None, "taux": 150}], [{"min": 0, "max": None, "taux": -1}]):
            with self.assertRaises(frappe.ValidationError, msg=str(mauvais)):
                G.valider_paliers(mauvais)

    def test_douziemes_liberes(self):
        jour = datetime.date(2026, 12, 6)
        self.assertEqual((G._mois_liberes(2025, jour), G._mois_liberes(2026, jour), G._mois_liberes(2027, jour)), (12, 12, 0))
        self.assertEqual(G._mois_liberes(2026, datetime.date(2026, 1, 3)), 1)                             # janvier compte


class TestGardes(unittest.TestCase):
    def test_lecture_direction_et_responsables_des_ventes(self):
        with patch.object(frappe, "only_for", side_effect=frappe.PermissionError) as garde:
            with self.assertRaises(frappe.PermissionError):
                G.etat(2026)
        garde.assert_called_once_with(G.LECTURE)

    def test_ecriture_direction_seulement_avant_toute_chose(self):
        with patch.object(frappe, "only_for", side_effect=frappe.PermissionError) as garde, \
                patch.object(frappe, "get_doc", side_effect=AssertionError("rien n'est lu")), \
                patch.object(frappe, "new_doc", side_effect=AssertionError("rien n'est créé")):
            for appel in (lambda: G.enregistrer("X", "[]"), lambda: G.creer(2027, "[]", groupe="Technicien"), lambda: G.reconduire(2026),
                          lambda: G.supprimer("X")):
                with self.assertRaises(frappe.PermissionError):
                    appel()
        self.assertEqual([a.args for a in garde.call_args_list], [(G.ECRITURE,)] * 4)

    def test_les_ecritures_sont_des_post(self):
        for f in (G.enregistrer, G.creer, G.reconduire, G.supprimer):
            self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[f], ["POST"], f.__name__)
            self.assertNotIn(f, frappe.guest_methods)

    def test_supprimer_annule_sans_effacer(self):
        """« comment supprimer une ristourne d'un barème » (06/12/2026) : annulé, gardé, avec une trace."""
        from unittest.mock import MagicMock
        doc = MagicMock(docstatus=1, palier_ristourne=[]); doc.name = "B"; doc.get.return_value = "Par tranches"
        with patch.object(frappe, "only_for"), patch.object(frappe, "get_doc", return_value=doc), \
                patch.object(frappe, "delete_doc", side_effect=AssertionError("jamais effacé")):
            self.assertEqual(G.supprimer("B"), {"name": "B", "supprime": True})
        doc.cancel.assert_called_once_with()
        self.assertIn("supprimé depuis la page Ristournes", doc.add_comment.call_args.args[1])

    def test_supprimer_un_bareme_deja_retire(self):
        from unittest.mock import MagicMock
        doc = MagicMock(docstatus=2)
        with patch.object(frappe, "only_for"), patch.object(frappe, "get_doc", return_value=doc), \
                patch.object(frappe, "throw", side_effect=frappe.ValidationError):
            with self.assertRaises(frappe.ValidationError):
                G.supprimer("B")
        doc.cancel.assert_not_called()

    def test_recreer_apres_une_suppression(self):
        """Le nom d'un barème vient du client et des dates : après une suppression, le nouveau part de l'annulé."""
        with patch.object(frappe, "get_all", return_value=["TAURUS--2026-01-01-2026-12-31"]) as lus:
            self.assertEqual(G._deja_supprime("TAURUS", None, "2026-01-01", "2026-12-31"), "TAURUS--2026-01-01-2026-12-31")
        filtres = lus.call_args.kwargs["filters"]
        self.assertIn(["docstatus", "=", 2], filtres)
        self.assertIn(["client", "=", "TAURUS"], filtres)
        with patch.object(frappe, "get_all", return_value=[]) as lus:
            self.assertIsNone(G._deja_supprime(None, "Technicien", "2026-01-01", "2026-12-31"))
        self.assertIn(["client", "is", "not set"], lus.call_args.kwargs["filters"])        # pas le barème d'un client du groupe
        import inspect
        for f in (G.creer, G.reconduire):
            self.assertIn("doc.amended_from = _deja_supprime(", inspect.getsource(f))

    def test_la_page(self):
        dossier = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "booking_ristourne", "page", "ristournes")
        with open(os.path.join(dossier, "ristournes.json"), encoding="utf-8") as f:
            page = json.load(f)
        self.assertEqual({r["role"] for r in page["roles"]}, set(G.LECTURE))
        with open(os.path.join(dossier, "ristournes.js"), encoding="utf-8") as f:
            entree = f.read()
        self.assertIn('frappe.pages["ristournes"].on_page_load', entree)
        self.assertIn("/assets/booking_ristourne/js/vue_ristournes.js", entree)
        with open(os.path.join(dossier, "..", "..", "..", "public", "js", "vue_ristournes.js"), encoding="utf-8") as f:
            js = f.read()
        for attendu in ( "function rs_calcul(total, paliers, mode)", "if (mode === RS_TOUT)", "rs-total", ".rs-reconduire", "e.peut_regler"):
            self.assertIn(attendu, js)
        # « ajoute-moi le % par rapport à leur chiffre d'affaires global » (06/12/2026) : ristourne ÷ achats du client ;
        # le total compare la ristourne aux achats de ceux qui l'ont gagnée, pas à ceux de tous les clients à barème.
        # … « et aussi par rapport au TTC » : la ristourne reste calculée sur le HT, le TTC sert à comparer.
        for attendu in ("% du HT", "% du TTC", "rs_part(g.ristourne, g.achats)", "rs_part(g.ristourne, g.achats_ttc)",
                        "rs_part(t.gagne, achats_gagnants)", "rs_part(t.gagne, ttc_gagnants)"):
            self.assertIn(attendu, js)
        # « lorsque c'est par tranches, comment je peux ajouter les tranches ? » : dans la fenêtre d'ajout elle-même.
        for attendu in ("rs-nt-ajouter", "+ Ajouter une tranche", "p.unshift({ min: 0, max: l[0].seuil, taux: 0 })"):
            self.assertIn(attendu, js)
        self.assertNotIn("« Modifier » pour ajouter des tranches", js)
        # « pour Taurus comment ça se fait » : un client à barème propre qui n'a encore rien gagné n'est pas caché.
        self.assertIn("g.ristourne > 0 || g.propre", js)
        self.assertIn("montres.map(ligne_gain)", js)
        # « ajoute une case chiffre d'affaires de déclenchement » (06/12/2026) : sur la carte, en modification, à la
        # création. C'est la première tranche à 0 %, montrée pour ce qu'elle est — rien de plus n'est enregistré.
        self.assertGreaterEqual(js.count("Chiffre d’affaires de déclenchement"), 4)
        for attendu in ("const rs_declenchement = (paliers) =>", 'class="rs-declenchement"', "rs_apres_declenchement(paliers)",
                        "[{ min: 0, max: declenchement, taux: 0 }]"):
            self.assertIn(attendu, js)
        for attendu in ("rs-supprimer", 'RS_API + ".supprimer"', "Le barème supprimé reste dans l’historique."):
            self.assertIn(attendu, js)
        import inspect
        source = inspect.getsource(G._gains)
        self.assertIn("sum(base_net_total), sum(base_grand_total)", source)
        self.assertIn("**calcul(total, b[\"paliers\"], b[\"mode\"])", source)      # le calcul part toujours du HT


if __name__ == "__main__":
    unittest.main()
