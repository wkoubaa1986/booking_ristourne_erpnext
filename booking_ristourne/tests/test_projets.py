# -*- coding: utf-8 -*-
"""Cagnotte « Projets » (20/12/2026) : un client pro nous apporte un client final (booking_ristourne.projets).

Sa règle : « 15 % de la valeur hors taxe de la vente, dans la limite de la réduction qu'ils ont par article » ; la
cagnotte s'utilise « en remise directe sur sa commande, en plus de la ristourne ».

Sans base : `../../env/bin/python -m unittest booking_ristourne.tests.test_projets` depuis apps/booking_ristourne.
"""
from __future__ import annotations

import inspect
import json
import os
import unittest
from unittest.mock import patch

import frappe

from booking_ristourne import projets as P
from booking_ristourne import sales_order

ICI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def ligne(article, qte, ttc, ht, **plus):
    return dict({"item_code": article, "item_name": article, "qty": qte, "uom": "Pièce", "stock_uom": "Pièce",
                 "conversion_factor": 1, "amount": ttc, "net_amount": ht, "distributed_discount_amount": 0,
                 "modele": None, "tva": None}, **plus)


def prix(article, valeur, uom="Pièce", **plus):
    return dict({"item_code": article, "uom": uom, "price_list_rate": valeur, "valid_from": None, "valid_upto": None}, **plus)


class TestCommissionDUneLigne(unittest.TestCase):
    def test_le_taux_plein_quand_sa_remise_est_plus_grande(self):
        # vendu 1 000 HT, son prix 740 (26 % de remise) : 15 % = 150
        self.assertEqual(P.commission_ligne(1000, 740, 15), 150.0)

    def test_plafonnee_a_sa_remise(self):
        # vendu 500 HT, son prix 450 (10 % de remise) : 50, pas 75
        self.assertEqual(P.commission_ligne(500, 450, 15), 50.0)

    def test_le_vendeur_a_deja_remise_le_client_final(self):
        # prix public 1 000, vendu 800, son prix 740 : il ne reste que 60 d'écart
        self.assertEqual(P.commission_ligne(800, 740, 15), 60.0)

    def test_rien_a_son_prix_ou_en_dessous(self):
        self.assertEqual(P.commission_ligne(740, 740, 15), 0.0)
        self.assertEqual(P.commission_ligne(700, 740, 15), 0.0)

    def test_rien_sans_prix_pro_ni_sans_taux(self):
        self.assertEqual(P.commission_ligne(1000, None, 15), 0.0)
        self.assertEqual(P.commission_ligne(1000, 740, 0), 0.0)

    def test_un_retour_reprend_ce_qui_a_ete_donne(self):
        self.assertEqual(P.commission_ligne(-1000, 740, 15), -150.0)
        self.assertEqual(P.commission_ligne(-500, 450, 15), -50.0)


class TestHorsTaxe(unittest.TestCase):
    def test_les_listes_sont_ttc_quand_la_taxe_est_incluse(self):
        self.assertAlmostEqual(P.facteur_ht(119, 100), 100 / 119)

    def test_la_remise_globale_n_est_pas_de_la_taxe(self):
        # 119 TTC, 100 HT, dont 10 de remise globale répartis : le facteur reste 100 / 119
        self.assertAlmostEqual(P.facteur_ht(119, 90, 10), 100 / 119)

    def test_hors_taxe_ou_vide(self):
        self.assertEqual(P.facteur_ht(100, 100), 1.0)
        self.assertEqual(P.facteur_ht(0, 0), 1.0)

    def test_un_retour_negatif(self):
        self.assertAlmostEqual(P.facteur_ht(-119, -100), 100 / 119)

    def test_la_tva_de_la_fiche_article_passe_avant_la_ligne(self):
        # commande exonérée : la ligne est déjà hors taxe (100 = 100), mais la LISTE reste TTC
        self.assertAlmostEqual(P.facteur_ht(100, 100, 0, tva=19), 1 / 1.19)
        self.assertAlmostEqual(P.facteur_ht(107, 100, 0, tva=7), 1 / 1.07)


class TestPrixDuPro(unittest.TestCase):
    def test_l_article_dans_son_unite(self):
        self.assertEqual(P.choisir_prix([prix("A", 74)], "A", None, "Pièce", "Pièce", 1, "2026-12-20"), 74.0)

    def test_le_modele_si_la_variante_n_a_pas_de_prix(self):
        self.assertEqual(P.choisir_prix([prix("MODELE", 60)], "A-BLEU", "MODELE", "Pièce", "Pièce", 1, None), 60.0)

    def test_l_unite_de_stock_convertie(self):
        # prix au mètre, vendu en rouleau de 100 m
        self.assertEqual(P.choisir_prix([prix("T", 3, uom="Meter")], "T", None, "Rouleau", "Meter", 100, None), 300.0)

    def test_un_prix_perime_ne_compte_pas(self):
        liste = [prix("A", 50, valid_upto="2026-06-30"), prix("A", 74, valid_from="2026-07-01")]
        self.assertEqual(P.choisir_prix(liste, "A", None, "Pièce", "Pièce", 1, "2026-12-20"), 74.0)
        self.assertEqual(P.choisir_prix(liste, "A", None, "Pièce", "Pièce", 1, "2026-03-01"), 50.0)

    def test_pas_de_prix(self):
        self.assertIsNone(P.choisir_prix([prix("B", 10)], "A", None, "Pièce", "Pièce", 1, None))
        self.assertIsNone(P.choisir_prix([prix("A", 0)], "A", None, "Pièce", "Pièce", 1, None))


class TestCalculDUneCommande(unittest.TestCase):
    """Taxe de 19 % incluse : 1 190 TTC = 1 000 HT."""

    def test_l_exemple_propose_au_proprietaire(self):
        lignes = [
            ligne("OSMO", 1, 1190, 1000),        # son prix 880,6 TTC = 740 HT  → 150
            ligne("FILTRE", 1, 595, 500),        # son prix 535,5 TTC = 450 HT  → 50 (plafonné)
            ligne("M-I-OD", 1, 119, 100, service=True),   # main d'œuvre → rien
            ligne("SANS", 1, 119, 100),          # pas dans sa liste → rien
            ligne("PAREIL", 1, 119, 100),        # même prix que le public → rien
        ]
        liste = [prix("OSMO", 880.6), prix("FILTRE", 535.5), prix("PAREIL", 119), prix("M-I-OD", 50)]
        r = P.calculer_lignes(lignes, liste, 15, "2026-12-20")
        self.assertEqual(r["montant"], 200.0)
        self.assertEqual(r["ht"], 1800.0)
        self.assertEqual([l["commission"] for l in r["lignes"]], [150.0, 50.0, 0.0, 0.0, 0.0])
        self.assertEqual([l["motif"] for l in r["lignes"]], ["", "plafonne", "service", "sans_prix_pro", "sans_remise"])

    def test_bundle_compte_sur_la_ligne_vendue_puis_retour_partiel(self):
        ventes = [ligne("KIT", 2, 238, 200, stocke=0), ligne("KIT", -1, -119, -100, stocke=0)]
        resultat = P.calculer_lignes(ventes, [prix("KIT", 95.2)], 15)
        self.assertEqual([l["commission"] for l in resultat["lignes"]], [30, -15])
        self.assertEqual(resultat["montant"], 15)

    def test_exclusion_sur_le_groupe_de_la_fiche_et_non_sur_le_stock(self):
        fiches = {
            "KIT": {"item_group": "Osmoseurs", "is_stock_item": 0},
            "AUTRE": {"item_group": "Echange", "is_stock_item": 0},
            "M-I-OD": {"item_group": "Main d’œuvre", "is_stock_item": 0},
            "POSE": {"item_group": "Sous-groupe de pose", "is_stock_item": 0},
            "Tr": {"item_group": "Livraison", "is_stock_item": 1},
            "A-D": {"item_group": "Main d’œuvre", "is_stock_item": 0},  # accessoires, exception de prix_services
        }
        groupes = {"Main d’œuvre", "Sous-groupe de pose", "Livraison"}
        # Le formulaire ne décide pas lui-même des exclusions.
        lignes = [ligne(code, 1, 119, 100, service=(code == "KIT")) for code in fiches]
        with (patch.object(P, "_fiches_articles", return_value=fiches),
              patch.object(P, "_tva_des_articles", return_value={}),
              patch("customization_app.prix_services.groupes_services", return_value=groupes),
              patch.object(P, "liste_du_pro", return_value="Technicien"),
              patch.object(P, "_prix_de_la_liste", return_value=[prix(code, 59.5) for code in fiches])):
            resultat = P.calculer("PRO", lignes, 15)
        self.assertEqual([l["commission"] for l in resultat["lignes"]], [15, 15, 0, 0, 0, 15])
        self.assertEqual([l["motif"] for l in resultat["lignes"]], ["", "", "service", "service", "service", ""])
        self.assertEqual(resultat["montant"], 45)

    def test_bundle_plafonne_sans_prix_ou_vendu_au_tarif_pro(self):
        ventes = [ligne(code, 1, 119, 100, stocke=0) for code in ("KIT", "SANS", "PAREIL")]
        resultat = P.calculer_lignes(ventes, [prix("KIT", 113.05), prix("PAREIL", 119)], 15)
        self.assertEqual([l["motif"] for l in resultat["lignes"]], ["plafonne", "sans_prix_pro", "sans_remise"])
        self.assertEqual(resultat["montant"], 5)

    def test_apercu_explique_uniquement_les_motifs_rencontres(self):
        def apercu(*lignes):
            resultat = P.calculer_lignes(lignes, [prix("KIT", 59.5), prix("PAREIL", 119)], 15)
            with (patch.object(P, "frappe") as site,
                  patch.object(P, "reglages", return_value={"taux": 15}),
                  patch.object(P, "calculer", return_value=dict(resultat, liste="Technicien"))):
                site._dict = frappe._dict
                site.db.get_value.return_value = "Pro fictif"
                return inspect.unwrap(P.estimer)({P.CHAMP_APPORTEUR: "PRO", "items": lignes})["note_html"]

        kit = apercu(ligne("KIT", 1, 119, 100, stocke=0))
        self.assertIn("15,000 DT", kit)
        self.assertNotIn("main-d’œuvre", kit)
        self.assertIn("Aucun article", apercu())
        rien = apercu(ligne("LIV", 1, 119, 100, service=True), ligne("SANS", 1, 119, 100),
                      ligne("PAREIL", 1, 119, 100))
        self.assertIn("0,000 DT", rien)
        self.assertIn("main-d’œuvre et la livraison", rien)
        self.assertIn("1 ligne sans tarif pro", rien)
        self.assertIn("1 ligne au tarif pro ou en dessous", rien)

    def test_la_quantite_compte(self):
        r = P.calculer_lignes([ligne("OSMO", 3, 3570, 3000)], [prix("OSMO", 880.6)], 15)
        self.assertEqual(r["montant"], 450.0)
        self.assertEqual(r["lignes"][0]["prix_pro_ht"], 2220.0)

    def test_livraison_puis_retour_s_annulent(self):
        lignes = [ligne("OSMO", 1, 1190, 1000), ligne("OSMO", -1, -1190, -1000)]
        self.assertEqual(P.calculer_lignes(lignes, [prix("OSMO", 880.6)], 15)["montant"], 0.0)

    def test_commande_exoneree_le_prix_pro_est_ramene_hors_taxe(self):
        """Vu sur le dev le 20/12/2026 : sur un document exonéré les lignes sont HT (4 621,849 pour 5 500 TTC) ;
        comparer au prix pro TTC (4 632) ne donnait rien au lieu de 693,277."""
        exoneree = ligne("OSMO", 1, 4621.849, 4621.849, tva=19)
        r = P.calculer_lignes([exoneree], [prix("OSMO", 4632)], 15)
        self.assertEqual(r["lignes"][0]["prix_pro_ht"], 3892.437)
        self.assertEqual(r["montant"], 693.277)
        # la même vente, taxe incluse : même résultat
        incluse = ligne("OSMO", 1, 5500, 4621.849, tva=19)
        self.assertEqual(P.calculer_lignes([incluse], [prix("OSMO", 4632)], 15)["montant"], 693.277)

    def test_le_plafond_suit_le_prix_reellement_vendu(self):
        # le client final a eu 20 % de remise de ligne : 952 TTC = 800 HT, son prix reste 740 HT → 60
        r = P.calculer_lignes([ligne("OSMO", 1, 952, 800)], [prix("OSMO", 880.6)], 15)
        self.assertEqual(r["montant"], 60.0)
        self.assertEqual(r["lignes"][0]["motif"], "plafonne")


class TestCagnotte(unittest.TestCase):
    def test_disponible_est_le_libere_moins_l_utilise(self):
        self.assertEqual(P.solde_de(200, 50, 30),
                         {"libere": 200.0, "utilise": 50.0, "en_attente": 30.0, "disponible": 150.0, "a_regulariser": 0.0})

    def test_un_projet_annule_apres_utilisation_reste_a_regulariser(self):
        s = P.solde_de(0, 150)
        self.assertEqual((s["disponible"], s["a_regulariser"]), (0.0, 150.0))

    def test_les_groupes_un_par_ligne(self):
        self.assertEqual(P.lire_groupes("Technicien\n Quincaillerie \n\nCompte Pro"), ["Technicien", "Quincaillerie", "Compte Pro"])
        self.assertEqual(P.lire_groupes(None), [])


class TestEnPlusDeLaRistourne(unittest.TestCase):
    """La remise de la commande = ristourne + cagnotte : la cagnotte ne consomme pas le quota de ristourne."""

    def _so(self, **v):
        return frappe._dict(dict({"custom_ristourne_applied_amount": 0, "custom_projets_applied_amount": 0,
                                  "discount_amount": 0}, **v))

    def test_la_ristourne_suivie_reste_la_ristourne(self):
        so = self._so(custom_ristourne_applied_amount=30, custom_projets_applied_amount=150, discount_amount=180)
        self.assertEqual(sales_order._infer_applied_from_so(so, 500), 30.0)

    def test_ancienne_commande_sans_suivi_la_cagnotte_est_retiree(self):
        so = self._so(custom_projets_applied_amount=150, discount_amount=180)
        self.assertEqual(sales_order._infer_applied_from_so(so, 500), 30.0)

    def test_sans_cagnotte_rien_ne_change(self):
        self.assertEqual(sales_order._infer_applied_from_so(self._so(discount_amount=40), 25), 25.0)
        self.assertEqual(sales_order._infer_applied_from_so(self._so(custom_ristourne_applied_amount=40, discount_amount=40), 100), 40.0)


class TestQuiAccorde(unittest.TestCase):
    """« La cagnotte ne s'accorde que manuellement ; ceux qui l'accordent, c'est paramétrable. » (20/12/2026)"""

    def test_la_direction_accorde_toujours(self):
        self.assertTrue(P.peut_accorder_de("patron@x.tn", ["Sales User", P.DIRECTION], []))

    def test_une_personne_designee_accorde(self):
        self.assertTrue(P.peut_accorder_de("salma@x.tn", ["Sales User"], ["nejib@x.tn", "salma@x.tn"]))

    def test_un_vendeur_non_designe_n_accorde_pas(self):
        self.assertFalse(P.peut_accorder_de("vendeur@x.tn", ["Sales User", "Sales Manager"], ["salma@x.tn"]))

    def test_liste_vide_la_direction_seule(self):
        self.assertFalse(P.peut_accorder_de("vendeur@x.tn", ["Sales User"], []))
        self.assertFalse(P.peut_accorder_de("", [], [""]))
        self.assertFalse(P.peut_accorder_de(None, None, None))

    def test_la_validation_exige_le_droit_avant_tout_controle(self):
        source = inspect.getsource(P._valider_source)
        self.assertLess(source.index("_exiger_accordeur()"), source.index("_controler_apporteur(doc, conf)"))
        self.assertIn('_exiger_accordeur("retirer")', source)
        for fonction in (P.accorder, P.retirer):
            corps = inspect.getsource(fonction)
            self.assertIn("_exiger_accordeur(", corps)
            self.assertLess(corps.index("_exiger_accordeur("), corps.index("frappe.get_doc("))

    def test_le_reglage_et_les_champs_non_copies(self):
        with open(os.path.join(ICI, "fixtures", "doctype.json"), encoding="utf-8") as f:
            doctypes = [d for d in json.load(f)]
        noms = [d["name"] for d in doctypes]
        self.assertLess(noms.index(P.ACCORDEURS), noms.index(P.REGLAGES), "la table fille s'installe avant le réglage")
        fille = doctypes[noms.index(P.ACCORDEURS)]
        self.assertEqual(fille["istable"], 1)
        self.assertEqual([(c["fieldname"], c["options"]) for c in fille["fields"]], [("utilisateur", "User")])
        champ = next(c for c in doctypes[noms.index(P.REGLAGES)]["fields"] if c["fieldname"] == P.CHAMP_ACCORDEURS)
        self.assertEqual((champ["fieldtype"], champ["options"]), ("Table MultiSelect", P.ACCORDEURS))
        with open(os.path.join(ICI, "fixtures", "custom_field.json"), encoding="utf-8") as f:
            champs = {c["fieldname"]: c for c in json.load(f) if c["dt"] == "Sales Order"}
        # Dupliquer une commande ne doit jamais accorder une cagnotte.
        for nom in (P.CHAMP_APPORTEUR, P.CHAMP_TAUX):
            self.assertEqual(champs[nom]["no_copy"], 1)

    def test_l_ecran_ne_laisse_accorder_que_les_autorises(self):
        with open(os.path.join(ICI, "public", "js", "sales_order_projets.js"), encoding="utf-8") as f:
            js = f.read()
        for attendu in ("c.peut_accorder", "💼 Accorder une cagnotte", "Retirer la cagnotte accordée",
                        "`${API}.accorder`", "`${API}.retirer`"):
            self.assertIn(attendu, js)


class TestBranchements(unittest.TestCase):
    def test_les_fonctions_ouvertes_sans_connexion(self):
        ouvertes = {n for n, f in vars(P).items()
                    if inspect.isfunction(f) and f.__module__ == P.__name__ and f in frappe.guest_methods}
        self.assertEqual(ouvertes, {"releve_fiche"})
        self.assertEqual(list(inspect.signature(P.releve_fiche).parameters), ["token"])

    def test_les_champs_et_les_journaux_sont_dans_les_fixtures(self):
        with open(os.path.join(ICI, "fixtures", "custom_field.json"), encoding="utf-8") as f:
            champs = {(c["dt"], c["fieldname"]) for c in json.load(f)}
        with open(os.path.join(ICI, "hooks.py"), encoding="utf-8") as f:
            hooks = f.read()
        for nom in (P.CHAMP_APPORTEUR, P.CHAMP_TAUX, P.CHAMP_CHOIX, P.CHAMP_APPLIQUE, "custom_projet_note",
                    "custom_projets_disponible"):
            self.assertIn(("Sales Order", nom), champs)
            self.assertIn('"%s"' % nom, hooks, "champ absent du filtre des fixtures : il ne serait jamais exporté")
        with open(os.path.join(ICI, "fixtures", "doctype.json"), encoding="utf-8") as f:
            doctypes = {d["name"]: d for d in json.load(f)}
        for nom in (P.APPORTE, P.UTILISE):
            self.assertIn(nom, doctypes)
            self.assertEqual(doctypes[nom]["is_submittable"], 0)
        reglages = {c["fieldname"] for c in doctypes[P.REGLAGES]["fields"]}
        for champ in P.DEFAUTS:
            self.assertIn(champ, reglages)

    def test_le_reglage_est_a_part_d_aquaworld_settings(self):
        # 21/12 : le réglage s'ouvre depuis l'onglet « Relances, partenaires et réglages », plus depuis AquaWorld Settings.
        with open(os.path.join(ICI, "fixtures", "doctype.json"), encoding="utf-8") as f:
            doctypes = {d["name"]: d for d in json.load(f)}
        self.assertEqual(P.REGLAGES, "Config Cagnotte Projets")
        reglage = doctypes[P.REGLAGES]
        self.assertEqual((reglage["issingle"], reglage["istable"], reglage["custom"]), (1, 0, 1))
        # Décider qui accorde reste à la direction.
        self.assertEqual([(p["role"], p["write"]) for p in reglage["permissions"]], [("System Manager", 1)])
        self.assertTrue(all(c["parent"] == P.REGLAGES for c in reglage["fields"] + reglage["permissions"]))
        restes = [c["fieldname"] for c in doctypes["AquaWorld Settings"]["fields"] if "projets" in c["fieldname"]]
        self.assertEqual(restes, [])

    def test_le_script_de_la_commande_pose_les_deux_remises(self):
        with open(os.path.join(ICI, "fixtures", "client_script.json"), encoding="utf-8") as f:
            script = next(s for s in json.load(f) if s["name"] == "Ristourne")["script"]
        for attendu in ("booking_ristourne.projets.disponible_pour_commande", P.CHAMP_CHOIX, P.CHAMP_APPLIQUE,
                        "custom_ristourne_applied_amount"):
            self.assertIn(attendu, script)

    def test_la_fiche_client_a_son_onglet(self):
        with open(os.path.join(ICI, "www", "fiche_client.html"), encoding="utf-8") as f:
            page = f.read()
        for attendu in ('id="nav-projets"', 'id="tab-projets"', "booking_ristourne.projets.releve_fiche"):
            self.assertIn(attendu, page)


if __name__ == "__main__":
    unittest.main()
