"""Historique public : SQL réel sur base éphémère, sans mutation du site DEV."""
from datetime import datetime
import inspect
import json
import re
import sqlite3
from unittest import TestCase
from unittest.mock import MagicMock, patch

import frappe

from booking_ristourne import fiche_achats as fa


class TestFicheAchats(TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        for config in fa.DOCUMENTS.values():
            self.conn.execute(f"""CREATE TABLE `tab{config['doctype']}` (
                name TEXT, customer TEXT, docstatus INTEGER, transaction_date TEXT,
                posting_date TEXT, grand_total NUMERIC, net_total NUMERIC, currency TEXT,
                status TEXT, is_return INTEGER, remarks TEXT, base_net_total NUMERIC,
                discount_amount NUMERIC DEFAULT 0, per_delivered NUMERIC DEFAULT 0,
                delivery_status TEXT DEFAULT 'Not Delivered')""")
        # Pastilles « ristourne appliquée » / « avoir utilisé » (08/12/2026).
        self.conn.execute("CREATE TABLE `tabRistourne used` (sales_order TEXT, customer TEXT, docstatus INTEGER, applied_amount TEXT)")
        self.conn.execute("CREATE TABLE `tabPayment Schedule` (parent TEXT, parenttype TEXT, mode_of_payment TEXT, payment_amount NUMERIC)")
        self.conn.execute("CREATE TABLE `tabSales Invoice Item` (parent TEXT, sales_order TEXT)")
        self.conn.execute("CREATE TABLE `tabDelivery Note Item` (parent TEXT, against_sales_order TEXT, net_amount NUMERIC)")
        for name, jour, montant in (("SO-Z", "2026-03-01", 20), ("SO-A", "2026-03-01", 10),
                                    ("SO-JAN", "2026-01-01", 119), ("SO-2025", "2025-12-31", 7),
                                    ("SO-2024", "2024-12-31", 8)):
            self._insert("commandes", name, jour, montant)
        self._insert("commandes", "SECRET-AUTRE-CLIENT", "2026-05-01", 99999, client="CLIENT-B")
        self._insert("commandes", "SECRET-BROUILLON", "2026-05-01", 99999, docstatus=0)
        self._insert("commandes", "SECRET-ANNULE", "2026-05-01", 99999, docstatus=2)
        self._insert("livraisons", "BL-A", "2026-01-01", 180, statut="Completed")
        self._insert("livraisons", "BL-RETOUR", "2026-02-01", -20, retour=1, statut="Return")
        self._insert("factures", "FACT-A", "2026-01-01", 100, statut="Paid")
        self._insert("factures", "AVOIR-A", "2026-02-01", -10, retour=1, statut="Return")
        self._insert("factures", "FACT-EUR", "2026-01-02", 40, devise="EUR", statut="Unpaid")
        self.instant = datetime(2026, 12, 8, 10, 30)
        self.cache = MagicMock()
        self.cache.get_value.side_effect = lambda key: {"session_token_jeton-A": "CLIENT-A", "session_token_jeton-B": "CLIENT-B"}.get(key)
        self._patch("frappe.cache", return_value=self.cache)
        self._patch("frappe.get_system_settings", return_value="Commercial Rounding")
        self.allowed = self._patch("booking_ristourne.ristourne._is_fiche_client_allowed", return_value=True)
        self.sql = self._patch("frappe.db.sql", side_effect=self._sql)
        self._patch("booking_ristourne.fiche_achats.now_datetime", side_effect=lambda: self.instant)

    def _patch(self, *args, **kwargs):
        p = patch(*args, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def _insert(self, type_document, name, jour, montant, client="CLIENT-A", docstatus=1,
                devise="TND", retour=0, statut="To Deliver and Bill", ht=None, remise=0):
        table = fa.DOCUMENTS[type_document]["doctype"]
        self.conn.execute(f"INSERT INTO `tab{table}` (name, customer, docstatus, transaction_date, posting_date, grand_total, "
                          "net_total, currency, status, is_return, remarks, base_net_total, discount_amount) "
                          "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                          (name, client, docstatus, jour, jour, montant, 100, devise, statut, retour, "SECRET-REMARQUE",
                           montant if ht is None else ht, remise))

    def _sql(self, query, values, as_dict):
        self.assertTrue(as_dict)
        self.assertTrue(query.lstrip().startswith("SELECT"))
        # Toute requête est bornée au client du jeton et aux documents validés ; celles des documents
        # de l'historique, en plus, à l'année demandée.
        self.assertRegex(query, r"customer = %\(client\)s AND (\w+\.)?docstatus = 1")
        if re.search(r"FROM `tab(Sales Order|Delivery Note|Sales Invoice)` WHERE customer", query):
            self.assertIn(">= %(debut)s", query)
            self.assertIn("< %(fin)s", query)
        values = dict(values)
        for cle, valeur in list(values.items()):
            if isinstance(valeur, tuple):
                noms = [f"{cle}_{i}" for i in range(len(valeur))]
                query = query.replace(f"%({cle})s", "(" + ", ".join(f"%({n})s" for n in noms) + ")")
                values.update(zip(noms, valeur))
        converted = re.sub(r"%\((\w+)\)s", r":\1", query)
        return [dict(row) for row in self.conn.execute(converted, values).fetchall()]

    def test_jetons_absent_invalide_expire_refuses_avant_sql(self):
        for token in (None, "", "invalid", "expired"):
            with self.subTest(token=token), self.assertRaises(frappe.AuthenticationError):
                fa.historique(token)
        self.sql.assert_not_called()

    def test_acces_revoque_refuse_avant_sql(self):
        self.allowed.return_value = False
        with self.assertRaises(frappe.PermissionError):
            fa.historique("jeton-A")
        self.sql.assert_not_called()

    def test_post_seul_et_aucun_parametre_client(self):
        self.assertEqual(list(inspect.signature(fa.historique).parameters), ["token", "annee", "type_document", "page", "taille"])
        self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[fa.historique], ["POST"])
        self.assertIn(fa.historique, frappe.guest_methods)
        with self.assertRaises(TypeError):
            fa.historique("jeton-A", customer="CLIENT-B")

    def test_token_isole_client_brouillons_annules_et_annees(self):
        a = fa.historique("jeton-A")
        self.assertEqual([d["reference"] for d in a["documents"]], ["SO-Z", "SO-A", "SO-JAN"])
        self.assertEqual(a["pagination"]["total"], 3)
        self.assertEqual(a["resumes"]["commandes"]["totaux"], [{"devise": "TND", "montant_ttc": 149}])
        self.assertNotIn("SECRET", json.dumps(a))
        b = fa.historique("jeton-B")
        self.assertEqual([d["reference"] for d in b["documents"]], ["SECRET-AUTRE-CLIENT"])
        self.assertEqual(b["pagination"]["total"], 1)

    def test_frontieres_30_juin_1_juillet_et_1_janvier(self):
        for jour in (datetime(2026, 1, 1), datetime(2026, 6, 30, 23, 59, 59)):
            self.instant = jour
            result = fa.historique("jeton-A", annee=2025)
            self.assertEqual(result["annees_disponibles"], [2026, 2025])
            self.assertEqual([d["reference"] for d in result["documents"]], ["SO-2025"])
        self.instant = datetime(2026, 7, 1)
        with self.assertRaises(frappe.ValidationError):
            fa.historique("jeton-A", annee=2025)
        self.assertEqual(fa.historique("jeton-A")["annees_disponibles"], [2026])
        self.instant = datetime(2027, 1, 1)
        result = fa.historique("jeton-A", annee=2026)
        self.assertEqual(result["annees_disponibles"], [2027, 2026])
        self.assertEqual(result["pagination"]["total"], 3)
        with self.assertRaises(frappe.ValidationError):
            fa.historique("jeton-A", annee=2025)

    def test_annees_interdites_jamais_remplacees_par_annee_courante(self):
        for year in (2024, 2025, 2027, "2026.0", "2026 OR 1=1", "", True):
            with self.subTest(year=year), self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
                fa.historique("jeton-A", annee=year)
        self.sql.assert_not_called()

    def test_parametres_pagination_et_type_bornes(self):
        for kwargs in ({"taille": 0}, {"taille": 51}, {"taille": "20.5"}, {"page": 0},
                       {"page": 10001}, {"page": True}, {"type_document": "Sales Order"},
                       {"type_document": "commandes` OR 1=1"}, {"type_document": None}):
            with self.subTest(kwargs=kwargs), self.assertRaises(frappe.ValidationError):
                fa.historique("jeton-A", **kwargs)
        self.sql.assert_not_called()

    def test_pagination_stable_sans_perte_sur_meme_date(self):
        premiere = fa.historique("jeton-A", page="1", taille="2")
        deuxieme = fa.historique("jeton-A", page=2, taille=2)
        self.assertEqual([d["reference"] for d in premiere["documents"] + deuxieme["documents"]], ["SO-Z", "SO-A", "SO-JAN"])
        self.assertEqual(premiere["pagination"], {"page": 1, "taille": 2, "total": 3, "pages": 2, "precedente": False, "suivante": True})
        self.assertEqual(deuxieme["pagination"], {"page": 2, "taille": 2, "total": 3, "pages": 2, "precedente": True, "suivante": False})
        self.assertEqual(premiere["resumes"], deuxieme["resumes"])
        self.assertEqual(fa.historique("jeton-A", page=3, taille=2)["documents"], [])

    def test_retours_avoirs_signes_totaux_ttc_separes_par_devise_et_type(self):
        bl = fa.historique("jeton-A", type_document="livraisons")
        self.assertEqual(bl["resumes"]["livraisons"], {"nombre": 2, "totaux": [{"devise": "TND", "montant_ttc": 160}]})
        self.assertEqual(bl["documents"][0]["libelle"], "Retour de livraison")
        self.assertEqual(bl["documents"][0]["montant_ttc"], -20)
        self.assertTrue(bl["documents"][0]["retour"])
        f = fa.historique("jeton-A", type_document="factures")
        self.assertEqual(f["resumes"]["factures"], {"nombre": 3, "totaux": [{"devise": "EUR", "montant_ttc": 40}, {"devise": "TND", "montant_ttc": 90}]})
        self.assertEqual(f["documents"][0]["libelle"], "Avoir")
        self.assertEqual(f["documents"][0]["montant_ttc"], -10)
        self.assertEqual(f["documents"][-1]["statut"], "Réglée")
        self.assertEqual(f["resumes"]["commandes"]["totaux"], [{"devise": "TND", "montant_ttc": 149}])
        self.assertNotIn("total", f)

    def test_date_propre_au_type_document(self):
        self.conn.execute("UPDATE `tabSales Order` SET posting_date='2025-12-31' WHERE name='SO-JAN'")
        self.conn.execute("UPDATE `tabDelivery Note` SET transaction_date='2025-12-31' WHERE name='BL-A'")
        self.conn.execute("UPDATE `tabSales Invoice` SET transaction_date='2025-12-31' WHERE name='FACT-A'")
        for type_document, attendu in (("commandes", "SO-JAN"), ("livraisons", "BL-A"), ("factures", "FACT-A")):
            result = fa.historique("jeton-A", type_document=type_document)
            self.assertIn(attendu, [d["reference"] for d in result["documents"]])
            self.assertEqual(next(d["date"] for d in result["documents"] if d["reference"] == attendu), "2026-01-01")

    def test_allowlist_recursive_et_pas_de_comptes_lies_ni_ecritures(self):
        with patch("booking_ristourne.comptes_lies.membres") as comptes, \
             patch("frappe.db.commit") as commit, patch("frappe.db.set_value") as update, \
             patch("frappe.get_doc") as get_doc, patch("frappe.log_error") as log_error, \
             patch("booking_ristourne.catalogue_client._tracer") as tracer:
            result = fa.historique("jeton-A")
        for mocked in (comptes, commit, update, get_doc, log_error, tracer):
            mocked.assert_not_called()
        self.cache.set_value.assert_not_called()
        self.assertEqual(set(result), {"mis_a_jour", "annee", "annees_disponibles", "type_document", "documents", "pagination",
                                       "resumes", "mensuel"})
        for row in result["documents"]:
            self.assertEqual(set(row), {"reference", "date", "libelle", "montant_ttc", "devise", "statut", "retour",
                                        "ristourne", "avoir", "livraison", "avant_ristourne"})
            self.assertEqual(set(row["livraison"]), {"etat", "pourcentage", "bons", "montant_livre"})
        self.assertEqual(set(result["mensuel"]), {"annee", "devise", "mois", "total_ht", "moyenne_ht", "livraisons"})
        for resume in result["resumes"].values():
            self.assertEqual(set(resume), {"nombre", "totaux"})
            for total in resume["totaux"]:
                self.assertEqual(set(total), {"devise", "montant_ttc"})

    # ------------------------------------------------------------------ pastilles et achats mensuels (08/12/2026)

    def _ristourne(self, commande, montant, client="CLIENT-A", docstatus=1):
        self.conn.execute("INSERT INTO `tabRistourne used` VALUES (?, ?, ?, ?)", (commande, client, docstatus, str(montant)))

    def _echeance(self, parent, montant, parenttype="Sales Order", mode=fa.MODE_AVOIR):
        self.conn.execute("INSERT INTO `tabPayment Schedule` VALUES (?, ?, ?, ?)", (parent, parenttype, mode, montant))

    def test_pastilles_des_commandes(self):
        self._ristourne("SO-A", "12.49999999999998")      # le journal garde des flottants en texte
        self._ristourne("SO-Z", 1e-13)                     # reste d'arrondi : pas de pastille
        self._ristourne("SO-JAN", 40, docstatus=2)          # annulé
        self._ristourne("SO-JAN", 40, client="CLIENT-B")    # autre client
        self._echeance("SO-Z", 30)
        self._echeance("SO-Z", 70, mode="Dette non payée")
        docs = {d["reference"]: d for d in fa.historique("jeton-A")["documents"]}
        self.assertEqual((docs["SO-A"]["ristourne"], docs["SO-A"]["avoir"]), (12.5, 0.0))
        self.assertEqual((docs["SO-Z"]["ristourne"], docs["SO-Z"]["avoir"]), (0.0, 30.0))
        # Le montant affiché est déjà net de la ristourne : le total d'avant est montré à côté (24/12/2026).
        self.assertEqual(docs["SO-A"]["avant_ristourne"], round(docs["SO-A"]["montant_ttc"] + 12.5, 3))
        self.assertIsNone(docs["SO-Z"]["avant_ristourne"])
        self.assertEqual((docs["SO-JAN"]["ristourne"], docs["SO-JAN"]["avoir"]), (0.0, 0.0))

    def test_pastilles_des_factures(self):
        self.conn.execute("UPDATE `tabSales Invoice` SET discount_amount = 10 WHERE name = 'FACT-A'")
        self.conn.executemany("INSERT INTO `tabSales Invoice Item` VALUES (?, ?)",
                              [("FACT-A", "SO-A"), ("FACT-A", "SO-Z"), ("FACT-A", None), ("AVOIR-A", "SO-A")])
        self._ristourne("SO-A", 12.5)
        self._echeance("SO-Z", 30)
        self._echeance("FACT-EUR", 5, parenttype="Sales Invoice")
        docs = {d["reference"]: d for d in fa.historique("jeton-A", type_document="factures")["documents"]}
        # ristourne de la commande plafonnée à la remise de la facture ; avoir posé sur la commande
        self.assertEqual((docs["FACT-A"]["ristourne"], docs["FACT-A"]["avoir"]), (10.0, 30.0))
        self.assertEqual((docs["AVOIR-A"]["ristourne"], docs["AVOIR-A"]["avoir"]), (0.0, 0.0))
        self.assertEqual((docs["FACT-EUR"]["ristourne"], docs["FACT-EUR"]["avoir"]), (0.0, 5.0))
        livraisons = fa.historique("jeton-A", type_document="livraisons")["documents"]
        self.assertTrue(all(d["ristourne"] == 0 and d["avoir"] == 0 for d in livraisons))

    def test_pastilles_facture_pure(self):
        r = {"SO-1": 20.0, "SO-2": 5.0}
        a = {"SO-1": 50.0}
        self.assertEqual(fa.pastilles_facture(["SO-1", "SO-2"], r, a, 0.0, 30.0, 100.0), (25.0, 50.0))
        self.assertEqual(fa.pastilles_facture(["SO-1"], r, a, 0.0, 0.0, 100.0), (0.0, 50.0))      # facture sans la remise
        self.assertEqual(fa.pastilles_facture(["SO-1"], r, a, 0.0, 30.0, 40.0), (20.0, 40.0))     # avoir plafonné au TTC
        self.assertEqual(fa.pastilles_facture(["SO-1"], r, a, 8.0, 30.0, 100.0), (20.0, 8.0))     # avoir propre d'abord
        self.assertEqual(fa.pastilles_facture([], r, a, 0.0, 30.0, 100.0), (0.0, 0.0))

    def test_achats_par_mois_pure(self):
        rows = [{"jour": "2026-01-05", "ht": 100, "is_return": 0}, {"jour": "2026-01-20", "ht": 50, "is_return": 0},
                {"jour": "2026-02-03", "ht": -20, "is_return": 1}, {"jour": "2026-03-31", "ht": 10, "is_return": 0}]
        m = fa.achats_par_mois(rows, 2026, "2026-03-10")
        self.assertEqual([x["ht"] for x in m["mois"][:4]], [150, -20, 10, 0])
        self.assertEqual([x["livraisons"] for x in m["mois"][:3]], [2, 0, 1])
        self.assertEqual([x["mois"] for x in m["mois"] if x["en_cours"]], [3])
        self.assertEqual([x["mois"] for x in m["mois"] if x["a_venir"]], list(range(4, 13)))
        self.assertEqual(m["total_ht"], 140)
        self.assertEqual(m["moyenne_ht"], 65)          # janvier et février, mois complets
        self.assertEqual(m["livraisons"], 3)
        self.assertEqual(m["mois"][7]["libelle"], "Août")
        passee = fa.achats_par_mois(rows, 2025, "2026-03-10")
        self.assertFalse(any(x["a_venir"] or x["en_cours"] for x in passee["mois"]))
        self.assertEqual(passee["moyenne_ht"], round(140 / 12, 3))
        debut = fa.achats_par_mois([], 2026, "2026-01-15")
        self.assertEqual((debut["moyenne_ht"], debut["total_ht"]), (0.0, 0))

    def test_mensuel_de_l_historique(self):
        self._insert("livraisons", "BL-HT", "2026-01-15", 119, ht=100)
        self._insert("livraisons", "SECRET-BL-B", "2026-01-15", 999, client="CLIENT-B")
        self._insert("livraisons", "SECRET-BL-2025", "2025-11-15", 999)
        m = fa.historique("jeton-A", type_document="factures")["mensuel"]
        self.assertEqual(m["annee"], 2026)
        self.assertEqual(m["devise"], "TND")
        self.assertEqual(m["mois"][0]["ht"], 280)       # BL-A 180 + BL-HT 100 (HT, pas TTC)
        self.assertEqual(m["mois"][0]["livraisons"], 2)
        self.assertEqual(m["mois"][1]["ht"], -20)       # retour déduit de son mois
        self.assertTrue(m["mois"][11]["en_cours"])
        self.assertEqual(m["total_ht"], 260)

    def test_livraison_de_commande_pure(self):
        bon = {"reference": "BL-1", "date": "2026-03-02", "retour": 0, "ttc": 119, "net": 100, "net_commande": 100}
        l = fa.livraison_de_commande(100, "Fully Delivered", [bon])
        self.assertEqual((l["etat"], l["pourcentage"], l["montant_livre"]), ("livree", 100, 119))
        self.assertEqual(l["bons"], [{"reference": "BL-1", "date": "2026-03-02", "retour": False, "montant_ttc": 119}])
        # BL partagé entre deux commandes : sa part au prorata du HT de ses lignes
        self.assertEqual(fa.livraison_de_commande(40, "Partly Delivered", [dict(bon, net_commande=40)])["bons"][0]["montant_ttc"], 47.6)
        self.assertEqual(fa.livraison_de_commande(51.66, "Partly Delivered", [])["etat"], "partielle")
        self.assertEqual(fa.livraison_de_commande(99.999, "Partly Delivered", [])["etat"], "livree")
        self.assertEqual(fa.livraison_de_commande(0, "Not Delivered", [])["etat"], "non_livree")
        self.assertEqual(fa.livraison_de_commande(0, "Closed", [])["etat"], "cloturee")
        self.assertEqual(fa.livraison_de_commande(0, "Not Applicable", [])["etat"], "sans_objet")
        retour = fa.livraison_de_commande(100, "Fully Delivered", [bon, dict(bon, reference="RET-1", retour=1, ttc=-11.9, net=-10, net_commande=-10)])
        self.assertEqual(retour["bons"][1]["retour"], True)
        self.assertEqual(retour["montant_livre"], 107.1)

    def test_livraisons_des_commandes_et_statut_livree(self):
        self.conn.execute("UPDATE `tabSales Order` SET per_delivered = 100, delivery_status = 'Fully Delivered', status = 'To Bill' WHERE name = 'SO-A'")
        self.conn.execute("UPDATE `tabSales Order` SET per_delivered = 50, delivery_status = 'Partly Delivered' WHERE name = 'SO-Z'")
        self._insert("livraisons", "BL-2025", "2025-12-30", 11.9, ht=10)            # BL d'une autre année : montré
        self._insert("livraisons", "SECRET-BL-B", "2026-03-05", 99, client="CLIENT-B")
        self._insert("livraisons", "BL-BROUILLON", "2026-03-05", 99, docstatus=0)
        self.conn.executemany("INSERT INTO `tabDelivery Note Item` VALUES (?, ?, ?)", [
            ("BL-A", "SO-A", 100), ("BL-A", "SO-A", 50), ("BL-2025", "SO-Z", 10),
            ("SECRET-BL-B", "SO-A", 99), ("BL-BROUILLON", "SO-A", 99)])
        self.conn.execute("UPDATE `tabDelivery Note` SET net_total = 150 WHERE name = 'BL-A'")
        self.conn.execute("UPDATE `tabDelivery Note` SET net_total = 10 WHERE name = 'BL-2025'")
        docs = {d["reference"]: d for d in fa.historique("jeton-A")["documents"]}
        self.assertEqual(docs["SO-A"]["statut"], "Livrée")
        self.assertEqual(docs["SO-A"]["livraison"]["etat"], "livree")
        self.assertEqual([b["reference"] for b in docs["SO-A"]["livraison"]["bons"]], ["BL-A"])
        self.assertEqual(docs["SO-A"]["livraison"]["bons"][0]["montant_ttc"], 180)
        self.assertEqual(docs["SO-Z"]["livraison"]["etat"], "partielle")
        self.assertEqual(docs["SO-Z"]["livraison"]["bons"][0]["reference"], "BL-2025")
        self.assertEqual(docs["SO-JAN"]["livraison"], {"etat": "non_livree", "pourcentage": 0, "bons": [], "montant_livre": 0})
        self.assertNotIn("SECRET", json.dumps(docs))
        self.assertNotIn("BROUILLON", json.dumps(docs))
        for type_document in ("livraisons", "factures"):
            self.assertTrue(all(d["livraison"] is None for d in fa.historique("jeton-A", type_document=type_document)["documents"]))
