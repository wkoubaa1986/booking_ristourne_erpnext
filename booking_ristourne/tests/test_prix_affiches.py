"""Parcours et impressions des tarifs sur données fictives, sans site, sans réseau."""

import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import frappe
import jinja2

from booking_ristourne import catalogue_client as C, impression, listes_prix
from customization_app import marge_minimale as M

ICI = Path(__file__).resolve().parents[1]
PALIERS = [dict(min_qty=q, pct=p, regle="R%d" % q, mixte=1, portee="famille G", cumul="scope")
           for q, p in ((10, 5), (30, 10), (70, 15))]


def fixture(typ, nom):
    lignes = json.loads((ICI / "fixtures" / (typ + ".json")).read_text())
    return next(x for x in lignes if x["name"] == nom)


class TestParcours(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("frappe.local.flags", frappe._dict(), create=True))
        self.articles = [frappe._dict(item_code=c, item_name="Article " + c, item_group="G",
                                      stock_uom="U", variant_of="Modele") for c in "AB"]
        self.calcul = M.Affichage([], dict(actif=1, taux=15, base=M.BASE_PRIX, arrondi=0.5))
        self.calcul.couts = {"A": 22.376, "B": 30}
        self.enterContext(patch.object(M, "Affichage", return_value=self.calcul))
        self.enterContext(patch.object(C, "_taux_tva", return_value={"A": 19, "B": 19}))
        self.enterContext(patch.object(C, "_prix", side_effect=lambda codes, l: {"Modele": 33 if l == "Pro" else 40}))
        self.regles = self.enterContext(patch.object(C, "_remises_quantite", return_value=dict.fromkeys("AB", PALIERS)))
        self.f = Mock()
        self.f.get_all.return_value = self.articles
        self.f._dict = frappe._dict
        self.f.utils.strip_html.side_effect = lambda x: x
        for module in (C, impression, listes_prix):
            self.enterContext(patch.object(module, "frappe", self.f))

    def imprimer(self, doc, nom="Liste prix client"):
        f = Mock()
        f.get_all.return_value = []
        f.get_doc.return_value = frappe._dict()
        f.db.get_value.return_value = None
        template = jinja2.Environment().from_string(fixture("print_format", nom)["html"])
        return template.render(doc=doc, frappe=f, aqua_prix_liste=impression.aqua_prix_liste,
                               aqua_marges_css=lambda x: "", aqua_pied_page=lambda: "",
                               aqua_identite=lambda: frappe._dict(comptes=[], lignes_entete=[], lignes_societe=[]),
                               json=json)

    def test_sans_tarif_client_ni_promotion_ni_palier_dans_les_deux_api_et_les_listes(self):
        self.articles[0].variant_of = None  # ni tarif propre ni tarif hérité
        self.regles.return_value["A"] = PALIERS + [
            dict(min_qty=1, montant=2, regle="M"), dict(min_qty=1, fixe=18, regle="F")]
        with patch.object(C, "_client_du_token", return_value="C"), \
                patch.object(C, "liste_de_prix_du_client", return_value="Pro"), \
                patch.object(C, "_appeler_product_search", return_value=["A"]), \
                patch.object(C, "_tracer"), patch.object(C, "_ids_site", return_value={}):
            article, = C.rechercher_articles("jeton", "article")["results"]
            selection, = C.actualiser_selection("jeton", [dict(item_code="A", qte=70, remises_quantite=PALIERS)])
        for fiche in (article, selection):
            self.assertIsNone(fiche["prix_ttc"])
            self.assertEqual(fiche["remises_quantite"], [])
            self.assertEqual(fiche["prix_unitaires"], {})
            self.assertNotIn("R70", json.dumps(fiche))
        lignes, promo = listes_prix.tarifs_equipe(["A"], "Pro")
        self.assertIsNone(lignes[0]["prix_ttc_promo"])
        self.assertEqual(promo["paliers_par_article"]["A"], [])
        ligne = frappe._dict(articles="A", nom_article="Article A", group_articles="G", custom_quantite=70,
                             prix_ttc="", prix_ttc_promo="18", custom_remise_quantite="INTERDIT",
                             custom_prochain_palier="INTERDIT", réduction_spécial_article="INTERDIT")
        doc = frappe._dict(liste_articles=[ligne], liste_des_prix="Pro",
                           group_articles=[frappe._dict(goup_articles="G", réduction_spécial_group="INTERDIT")])
        verifiee, = impression.aqua_prix_liste(doc)
        self.assertEqual((verifiee.paliers, verifiee.prix_ttc_promo, verifiee.custom_total_ttc), ([], "", ""))
        for nom in ("Liste prix client", "Liste des prix"):
            texte = self.imprimer(doc, nom)
            for interdit in ("INTERDIT", "dès 70", "dès 1", "✔"):
                self.assertNotIn(interdit, texte)

    def test_liste_sans_quantites_affiche_les_paliers_sans_les_appliquer(self):
        self.calcul.couts["A"] = 10
        lignes = [frappe._dict(articles="A", prix_ttc="33", custom_quantite=q, custom_total_ttc="99",
                              custom_remise_quantite="INTERDIT") for q in (None, 0, "") * 4]
        doc = frappe._dict(liste_articles=lignes, liste_des_prix="Pro")
        for l in impression.aqua_prix_liste(doc):
            self.assertFalse(l.custom_remise_quantite or l.custom_total_ttc)
        texte = self.imprimer(doc)
        for mention in ("-5 % dès 10", "-10 % dès 30", "-15 % dès 70", "<strong>33</strong>"):
            self.assertIn(mention, texte)
        for interdit in ("INTERDIT", "✔", "Vous économisez", '<table class="recap">'):
            self.assertNotIn(interdit, texte)

    def test_cumul_et_total_limites_aux_lignes_demandees(self):
        self.calcul.couts["B"] = 22.376
        a = frappe._dict(articles="A", prix_ttc="33", custom_quantite=9)
        b = frappe._dict(articles="B", prix_ttc="33", custom_quantite=None)
        doc = frappe._dict(liste_articles=[a, b], liste_des_prix="Pro")
        premier, second = impression.aqua_prix_liste(doc)
        self.assertEqual((premier.custom_total_ttc, premier.custom_remise_quantite), ("297", ""))
        self.assertIsNone(second.custom_quantite)
        a.custom_quantite = 30
        premier, second = impression.aqua_prix_liste(doc)
        self.assertIs(type(premier.custom_quantite), int)
        self.assertEqual(premier.custom_total_ttc, "940.5")
        self.assertFalse(second.custom_remise_quantite or second.custom_total_ttc)
        texte = self.imprimer(doc)
        self.assertIn('class="centre">30<', texte)
        self.assertIn("940.500 DT", texte)
        self.assertEqual(texte.count("✔"), 1)

    def test_prix_herite_cout_par_variante_et_cumul_sans_reveler_les_paliers(self):
        a, b = C._lignes_liste(["A", "B"], "Pro")
        self.assertEqual((a["prix_ttc"], a["prix_ht"]), (33, 27.731))
        self.assertEqual((b["prix_ttc"], b["prix_ht"], b["prix_standard_ttc"], b["remise_pct"]), (42, 35.294, 42, 0))
        self.assertEqual(b["remises_quantite"], [])
        self.assertEqual(a["remises_quantite"], PALIERS[:1])
        for cle in ["R30", "R70", "cout", "marge", "releve"]:
            self.assertNotIn(cle, json.dumps([a, b]))
        cumuls = C._cumuls_mixtes([a, b], {"A": 6, "B": 5})
        self.assertEqual(cumuls, {"scope": 11})
        ligne = C._ligne_document(a, 6, cumuls)
        self.assertEqual(ligne["custom_total_ttc"], "188.1")
        self.assertEqual(ligne["custom_prochain_palier"], "")
        self.assertEqual(C._ligne_document(b, 5, cumuls)["custom_total_ttc"], "210")

    def test_montant_palier_suivant_et_total(self):
        montant = dict(min_qty=20, montant=1, pct=0, regle="M")
        self.regles.return_value = {"A": [PALIERS[1], montant, dict(montant, montant=3, min_qty=10)]}
        a = C._fiches_prix(self.articles, "Pro")["A"]
        self.assertEqual(C._ligne_document(a, 2)["custom_prochain_palier"], "-1 DT dès 20")
        self.assertEqual(C._ligne_document(a, 30)["custom_total_ttc"], "960")

    def test_commande_et_fiche_meme_remise_atteinte(self):
        a = C._fiches_prix(self.articles, "Pro")["A"]
        for q, prix in ((5, 33), (10, 31.35), (30, 31.35), (70, 31.35)):
            with self.subTest(q=q):
                ligne = C._ligne_document(a, q)
                self.assertAlmostEqual(float(ligne["custom_total_ttc"]), prix * q)
                self.assertNotIn("10 %", ligne["custom_remise_quantite"])
                self.assertNotIn("15 %", ligne["custom_remise_quantite"])
                if q >= 10:
                    self.assertEqual(ligne["custom_prochain_palier"], "")

    def test_arrondi_unitaire_avant_le_total_de_la_selection(self):
        self.calcul.couts["A"] = 3.2
        a = C._fiches_prix(self.articles, "Pro", prix_document={"A": 4.75})["A"]
        self.assertEqual(a["prix_unitaires"], {"R10": 4.513})
        self.assertEqual(C._ligne_document(a, 30)["custom_total_ttc"], "135.39")

    def test_reprise_du_navigateur_sans_reutiliser_son_tarif(self):
        with patch.object(C, "_client_du_token", return_value="C"), patch.object(C, "liste_de_prix_du_client", return_value="Pro"):
            a, = C.actualiser_selection("jeton", [dict(item_code="A", qte=14, prix_ttc=1, remises_quantite=PALIERS)])
        self.assertEqual((a["prix_ttc"], a["qte"], a["remises_quantite"]), (33, 14, PALIERS[:1]))

    def test_formulaire_et_generation_de_nuit(self):
        items, promo = listes_prix.tarifs_equipe(["B", "A"], "Pro")
        self.assertEqual([x["price"] for x in items], [42, 33])
        self.assertEqual([x["prix_ttc_promo"] for x in items], [None, 31.35])
        self.assertEqual(promo["paliers_par_article"]["B"], [])
        self.assertNotIn("R30", json.dumps(promo))
        api = fixture("server_script", "gener liste prix")["script"]
        f = Mock(form_dict={"list_group_item": ["G"], "list_prix": "Pro"}, response={})
        f.get_all.side_effect = lambda dt, **kw: ["A", "B"] if dt == "Item" else []
        f.call.return_value = [items, promo]
        exec(api, {"frappe": f, "json": json})
        f.call.assert_called_once_with("booking_ristourne.listes_prix.tarifs_equipe", codes=["A", "B"], liste="Pro")
        self.assertEqual(f.response["message"], [list(reversed(items)), promo])
        self.assertIn('"gener liste prix"', fixture("server_script", "Génération liste des prix")["script"])
        js = fixture("client_script", "Traitement Liste Document")["script"]
        self.assertIn("tarifs_equipe", js)
        self.assertNotIn("Item Price", js)

    def test_anciens_pdf_recontroles_sans_modifier_le_document(self):
        ligne = frappe._dict(articles="A", group_articles="G", nom_article="Article A", prix_ttc="33",
                             réduction_spécial_article="INTERDIT", custom_quantite=30, prix_ttc_promo="28.05", custom_remise_quantite="-15 % dès 70",
                             custom_prochain_palier="-10 % dès 30", custom_total_ttc="891")
        doc = frappe._dict(liste_articles=[ligne], group_articles=[frappe._dict(goup_articles="G", réduction_spécial_group="INTERDIT")],
                           liste_des_prix="Pro", promo_json='{"group_descriptions":[{"description":"INTERDIT"}]}')
        for nom in ("Liste prix client", "Liste des prix"):
            texte = self.imprimer(doc, nom)
            self.assertIn("-5 % dès 10", texte)
            self.assertIn("31.35" if nom == "Liste des prix" else "940.5", texte)
            for x in ("28.05", "-15 %", "-10 %", "INTERDIT"):
                self.assertNotIn(x, texte)
        self.assertEqual(ligne.prix_ttc_promo, "28.05")
        self.assertEqual(ligne.custom_total_ttc, "891")

    def test_reimpression_ne_cree_pas_une_nouvelle_promotion_si_le_cout_baisse(self):
        a = C._fiches_prix(self.articles, "Pro")["A"]
        doc = frappe._dict(liste_articles=[C._ligne_document(a, 30)], liste_des_prix="Pro",
                           promo_json=json.dumps(C.promotions([a])))
        self.calcul.couts["A"] = 15
        l, = impression.aqua_prix_liste(doc)
        self.assertEqual((l.prix_ttc_promo, l.custom_total_ttc), ("31.35", "940.5"))
        self.assertEqual(l.paliers, ["-5 % dès 10 (famille G)"])

    def test_promotion_retiree_a_la_reimpression_si_le_cout_monte(self):
        a = C._fiches_prix(self.articles, "Pro")["A"]
        doc = frappe._dict(liste_articles=[C._ligne_document(a, 10)], liste_des_prix="Pro",
                           promo_json=json.dumps(C.promotions([a])))
        self.calcul.couts["A"] = 24
        l, = impression.aqua_prix_liste(doc)
        self.assertEqual((l.prix_ttc, l.prix_ttc_promo, l.custom_total_ttc, l.paliers), ("34", "", "340", []))
