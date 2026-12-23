"""Historique des paiements de la fiche client : où en est chaque règlement, sans rien d'interne."""
from datetime import date, datetime
import json
from unittest import TestCase
from unittest.mock import MagicMock, patch

import frappe

from booking_ristourne import fiche_paiements as fp

BANQUES = {"STE430127B - Zitouna - A&S", "BIAT - A&S", "Compte TAWFIR - Banque Zitouna - A&S"}
ZITOUNA = "STE430127B - Zitouna - A&S"
JOUR = date(2026, 12, 23)


def etat(mode, compte, piece="2026-12-01", **kw):
    return fp.etat_du_paiement(mode, compte, banques=BANQUES, jour=JOUR, date_piece=piece, **kw)


class TestEtatDuPaiement(TestCase):
    def test_cheque_et_traite_encore_chez_nous(self):
        self.assertEqual(etat("Chèque", "Chèques - A&S"), ("chez_nous", None))
        self.assertEqual(etat("Traite bancaire LC", "Traite Bancaire - A&S", echeance="2027-02-15"),
                         ("chez_nous", date(2027, 2, 15)))

    def test_papier_depose_a_la_banque(self):
        self.assertEqual(etat("Chèque", ZITOUNA), ("depose", None))
        self.assertEqual(etat("Chèque", ZITOUNA, echeance="2026-12-10"), ("depose", None))
        self.assertEqual(etat("Traite bancaire LC", ZITOUNA, echeance="2027-01-31"),
                         ("depose_echeance", date(2027, 1, 31)))
        self.assertEqual(etat("Chèque", "BIAT - A&S", encaisse_le="2026-12-05"), ("encaisse", date(2026, 12, 5)))

    def test_virement_especes_carte(self):
        self.assertEqual(etat("Virement", ZITOUNA), ("banque", None))
        self.assertEqual(etat("Espèces", "Compte TAWFIR - Banque Zitouna - A&S"), ("banque", None))
        self.assertEqual(etat("Espèces", "Espèces - A&S"), ("recu", None))
        self.assertEqual(etat("Espèces", "Economiq Aqua Solution - A&S"), ("recu", None))
        self.assertEqual(etat("Carte de crédit", "Cartes à encaisser - A&S",
                              attente_cartes="Cartes à encaisser - A&S"), ("carte", None))
        self.assertEqual(etat("Carte de crédit", "Cartes à encaisser - A&S"), ("carte", None))

    def test_cheque_remis_au_partenaire_est_recu(self):
        self.assertEqual(etat("Chèque", "Economiq Aqua Solution - A&S"), ("recu", None))

    def test_retenue_avoir_et_impaye(self):
        self.assertEqual(etat("Retenue a la source vente", "Avance  impôt société - A&S"), ("retenue", None))
        self.assertEqual(etat("Avoir client", "Débiteurs - A&S"), ("avoir", None))
        self.assertEqual(etat("Chèque", "Chèques sans provision - A&S"), ("impaye", None))
        self.assertEqual(etat("Traite bancaire LC", "Traite Bancaire sans provision - A&S"), ("impaye", None))

    def test_ce_qui_n_est_pas_un_reglement_est_masque(self):
        self.assertIsNone(etat("Dette non payée", "Dettes - A&S"))
        self.assertIsNone(etat("Dette non payée", "Livraison Aramex - A&S"))
        self.assertIsNone(etat("Perte de paiement", "Perte de non paiement - A&S"))
        self.assertIsNone(etat("Espèces", "Dettes - A&S"))

    def test_chaque_etat_a_son_libelle(self):
        codes = {"banque", "encaisse", "depose", "depose_echeance", "chez_nous", "recu", "carte", "retenue",
                 "avoir", "impaye", "impaye_regle", "enregistre"}
        self.assertEqual(set(fp.LIBELLES_ETAT), codes)
        self.assertEqual(etat("Mode inconnu", "Compte inconnu - A&S"), ("enregistre", None))
        self.assertIn("pas encore déposé", fp.LIBELLES_ETAT["chez_nous"])

    def test_reference_publique_seulement_pour_le_papier(self):
        self.assertEqual(fp._reference_publique("Chèque", " 4001056 "), "4001056")
        self.assertEqual(fp._reference_publique("Chèque", "0000164-Attijari Bank / BR:90029256"), "0000164-Attijari Bank")
        self.assertEqual(fp._reference_publique("Traite bancaire LC", "011730711975 - ABC / RE:FT26335FHBSR"),
                         "011730711975 - ABC")
        self.assertEqual(fp._reference_publique(
            "Traite bancaire LC", "Aramex N: 51330112256 / Traite N° 011791623416 - Al Baraka Bank / RE:FT26334C201D"),
            "011791623416 - Al Baraka Bank")
        self.assertIsNone(fp._reference_publique("Espèces", "note interne"))
        self.assertIsNone(fp._reference_publique("Virement", "4001056"))
        self.assertIsNone(fp._reference_publique("Chèque", "BR:90029256"))
        self.assertIsNone(fp._reference_publique("Chèque", "note interne"))
        self.assertIsNone(fp._reference_publique("Chèque", "1<b>x</b>"))
        self.assertIsNone(fp._reference_publique("Chèque", "9" * 41))


class TestHistorique(TestCase):
    def setUp(self):
        self.client = "CLIENT-A"
        self.instant = datetime(2026, 12, 23, 9, 0)
        self.cache = MagicMock()
        self.cache.get_value.side_effect = lambda key: {"session_token_jeton-A": self.client}.get(key)
        self._patch("frappe.cache", return_value=self.cache)
        self.allowed = self._patch("booking_ristourne.ristourne._is_fiche_client_allowed", return_value=True)
        self._patch("frappe.db.get_value", side_effect=lambda doctype, nom, champ: nom)
        self.get_all = self._patch("frappe.get_all", side_effect=self._get_all)
        self._patch("customization_app.credit_facture.comptes_bancaires_reglement", return_value=set(BANQUES))
        self._patch_object(fp, "_attente_cartes", return_value="Cartes à encaisser - A&S")
        self._patch_object(fp, "now_datetime", return_value=self.instant)
        # Le chèque impayé de l'exemple reste dû en entier ; le récapitulatif a ses propres tests.
        self.restants, self.soldees = {"PE-SECRET-6": 700.0}, set()
        self._patch_object(fp, "_impayes", side_effect=lambda client: (self.restants, self.soldees))
        self.recap = self._patch_object(fp, "_recapitulatif", return_value={"lignes": []})
        self.pieces = [
            self._piece("PE-SECRET-1", "2026-12-20", "Chèque", "Chèques - A&S", 1200, "4001056", "2026-12-28"),
            self._piece("PE-SECRET-2", "2026-12-15", "Virement", ZITOUNA, 500.5, "VIR-INTERNE", None),
            self._piece("PE-SECRET-3", "2026-12-10", "Dette non payée", "Dettes - A&S", 900, None, None),
            self._piece("PE-SECRET-4", "2026-12-05", "Traite bancaire LC", ZITOUNA, 3000, "T-77", "2027-01-31"),
            self._piece("PE-SECRET-5", "2026-12-01", "Espèces", "Espèces - A&S", 41.1, "SECRET-CAISSE", None),
            self._piece("PE-SECRET-6", "2026-11-20", "Chèque", "Chèques sans provision - A&S", 700, "55", None),
            self._piece("PE-SECRET-7", "2026-11-10", "Perte de paiement", "Perte de non paiement - A&S", 12, None, None),
        ]
        self.references = [
            frappe._dict(parent="PE-SECRET-1", reference_doctype="Sales Order", reference_name="SO-A",
                         allocated_amount=1200),
            frappe._dict(parent="PE-SECRET-1", reference_doctype="Sales Invoice", reference_name="SI-AUTRE-CLIENT",
                         allocated_amount=999),
            # Une même facture sur deux lignes (une par commande facturée) : une seule somme pour le client.
            frappe._dict(parent="PE-SECRET-2", reference_doctype="Sales Invoice", reference_name="SI-A",
                         allocated_amount=300),
            frappe._dict(parent="PE-SECRET-2", reference_doctype="Sales Invoice", reference_name="SI-A",
                         allocated_amount=200.5),
        ]
        self.fiches = {
            "SO-A": frappe._dict(name="SO-A", transaction_date="2026-12-18"),
            "SI-A": frappe._dict(name="SI-A", custom_numero_facture="2846", posting_date="2026-12-14"),
        }

    def _patch(self, *args, **kwargs):
        p = patch(*args, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def _patch_object(self, obj, name, **kwargs):
        p = patch.object(obj, name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    @staticmethod
    def _piece(nom, jour, mode, compte, montant, reference, echeance):
        return frappe._dict(name=nom, posting_date=jour, mode_of_payment=mode, paid_to=compte, paid_amount=montant,
                            reference_no=reference, reference_date=echeance, clearance_date=None,
                            unallocated_amount=0, remarks="SECRET-REMARQUE")

    def _get_all(self, doctype, filters=None, **kwargs):
        if doctype == "Payment Entry":
            self.assertEqual(filters["party_type"], "Customer")
            self.assertEqual(filters["party"], self.client)
            self.assertEqual(filters["docstatus"], 1)
            self.assertEqual(filters["payment_type"], "Receive")
            self.assertEqual(filters["posting_date"], ["between", [date(2026, 1, 1), date(2026, 12, 23)]])
            self.assertNotIn("remarks", kwargs["fields"])
            return self.pieces[:kwargs["limit_page_length"]]
        if doctype == "Payment Entry Reference":
            return [r for r in self.references if r.parent in filters["parent"][1]]
        self.assertIn(doctype, ("Sales Order", "Sales Invoice"))
        self.assertEqual(filters["customer"], self.client)
        self.assertNotIn("customer_name", kwargs["fields"])
        return [self.fiches[n] for n in filters["name"][1] if n in self.fiches]

    def test_projection_minimale_et_etats(self):
        resultat = fp.historique("jeton-A")
        lignes = resultat["paiements"]
        self.assertEqual([l["etat"] for l in lignes], ["chez_nous", "banque", "depose_echeance", "recu", "impaye"])
        self.assertEqual(lignes[0], {
            "date": "2026-12-20", "mode": "Chèque", "montant": 1200.0, "reference": "4001056",
            "echeance": "2026-12-28", "etat": "chez_nous", "libelle_etat": fp.LIBELLES_ETAT["chez_nous"],
            "date_etat": "2026-12-28", "famille": "chez_nous",
            "documents": [{"type": "commande", "numero": "SO-A", "date": "2026-12-18", "montant": 1200.0}],
            "non_affecte": 0.0, "reste": None,
        })
        self.assertEqual(lignes[1]["reference"], None)           # référence d'un virement : interne
        # La facture sort sous son numéro imprimé, jamais sous le nom de la pièce ; ses deux lignes n'en font qu'une.
        self.assertEqual(lignes[1]["documents"], [
            {"type": "facture", "numero": "FAC-12-2026-02846", "date": "2026-12-14", "montant": 500.5}])
        self.assertEqual((lignes[4]["etat"], lignes[4]["reste"], lignes[4]["non_affecte"]), ("impaye", None, 0.0))
        self.assertIs(resultat["recapitulatif"], self.recap.return_value)
        self.recap.assert_called_once_with(self.client, date(2026, 1, 1), date(2026, 12, 23), self.restants, self.soldees)
        self.assertEqual((lignes[2]["mode"], lignes[2]["date_etat"]), ("Traite", "2027-01-31"))
        self.assertEqual(resultat["depuis"], "2026-01-01")
        self.assertFalse(resultat["tronque"])
        brut = json.dumps(resultat, ensure_ascii=False)
        for secret in ("SECRET", "PE-", "SI-A", "AUTRE-CLIENT", "Dettes", "Perte", " - A&S"):
            self.assertNotIn(secret, brut)

    def test_totaux_distinguent_banque_et_chez_nous(self):
        totaux = fp.historique("jeton-A")["totaux"]
        self.assertEqual(totaux, {"total": 4741.6, "banque": 3500.5, "chez_nous": 1200.0, "nombre_chez_nous": 1})

    def test_cheque_impaye_regularise_en_partie_puis_en_entier(self):
        self.restants["PE-SECRET-6"] = 250.0
        resultat = fp.historique("jeton-A")
        impaye = resultat["paiements"][4]
        self.assertEqual((impaye["etat"], impaye["reste"], impaye["famille"]), ("impaye", 250.0, "impaye"))
        # Ce que le client a déjà régularisé compte dans ses règlements.
        self.assertEqual(resultat["totaux"]["total"], 5191.6)
        self.restants.clear()                      # un chèque sans restant : tout est régularisé
        impaye = fp.historique("jeton-A")["paiements"][4]
        self.assertEqual((impaye["etat"], impaye["libelle_etat"], impaye["reste"], impaye["famille"]),
                         ("impaye_regle", fp.LIBELLES_ETAT["impaye_regle"], None, "autre"))

    def test_impaye_passe_en_perte_n_est_pas_dit_regularise(self):
        self.restants.clear()
        self.soldees.add("PE-SECRET-6")
        self.assertEqual(fp.historique("jeton-A")["paiements"][4]["etat"], "impaye")

    def test_paiement_en_avance_pas_encore_affecte(self):
        self.pieces[1].unallocated_amount = 120.25
        self.pieces[5].unallocated_amount = 700       # sur un impayé, ce n'est pas une avance
        lignes = fp.historique("jeton-A")["paiements"]
        self.assertEqual([l["non_affecte"] for l in lignes], [0.0, 120.25, 0.0, 0.0, 0.0])

    def test_fenetre_de_douze_mois_jamais_avant_2026(self):
        self.instant = datetime(2027, 6, 15, 9, 0)
        self._patch_object(fp, "now_datetime", return_value=self.instant)
        self.get_all.side_effect = lambda doctype, filters=None, **kw: (
            self.assertEqual(filters["posting_date"], ["between", [date(2026, 6, 15), date(2027, 6, 15)]]) or []
        ) if doctype == "Payment Entry" else []
        resultat = fp.historique("jeton-A")
        self.assertEqual((resultat["depuis"], resultat["paiements"]), ("2026-06-15", []))

    def test_troncature_signalee(self):
        self.pieces = [self._piece(f"PE-{i}", "2026-12-01", "Espèces", "Espèces - A&S", 1, None, None)
                       for i in range(fp.HISTORIQUE_MAX + 5)]
        resultat = fp.historique("jeton-A")
        self.assertTrue(resultat["tronque"])
        self.assertEqual(len(resultat["paiements"]), fp.HISTORIQUE_MAX)

    def test_authentification_avant_toute_lecture(self):
        for token in (None, "", "jeton-inconnu"):
            with self.assertRaises(frappe.AuthenticationError):
                fp.historique(token)
        self.allowed.return_value = False
        with self.assertRaises(frappe.PermissionError):
            fp.historique("jeton-A")
        self.get_all.assert_not_called()

    def test_post_seulement_et_aucun_identifiant_client_en_argument(self):
        import inspect
        self.assertEqual(list(inspect.signature(fp.historique).parameters), ["token"])
        self.assertIn(fp.historique, frappe.guest_methods)
        self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[fp.historique], ["POST"])

    def test_lecture_sans_ecriture_ni_trace(self):
        with patch("frappe.db.commit") as commit, patch("frappe.db.set_value") as update, \
             patch("frappe.get_doc") as get_doc, patch("frappe.log_error") as log_error, \
             patch("booking_ristourne.catalogue_client._tracer") as tracer:
            fp.historique("jeton-A")
        for mocked in (commit, update, get_doc, log_error, tracer):
            mocked.assert_not_called()
        self.cache.set_value.assert_not_called()


class TestReglesPures(TestCase):
    def test_numero_imprime_de_la_facture(self):
        self.assertEqual(fp.numero_facture_public("2846", "2026-12-14"), "FAC-12-2026-02846")
        self.assertEqual(fp.numero_facture_public(7, date(2026, 1, 3)), "FAC-01-2026-00007")
        for numero, jour in ((None, "2026-12-14"), ("", "2026-12-14"), ("ACC-SINV-2026-00012", "2026-12-14"),
                             (0, "2026-12-14"), (12, None)):
            self.assertIsNone(fp.numero_facture_public(numero, jour))

    def test_part_regularisee_d_un_impaye(self):
        cheque, traite = "Chèques sans provision - A&S", "Traite Bancaire sans provision - A&S"
        self.assertEqual(fp.impaye_regularise("P1", cheque, 700, {"P1": 250}, set()), 450.0)
        self.assertEqual(fp.impaye_regularise("P1", cheque, 700, {}, set()), 700.0)
        self.assertEqual(fp.impaye_regularise("P1", cheque, 700, {"P1": 900}, set()), 0.0)
        # Une traite impayée n'a pas de suivi de régularisation : elle reste due en entier.
        self.assertEqual(fp.impaye_regularise("P1", traite, 700, {}, set()), 0.0)

    def test_nature_du_reglement(self):
        for mode, compte, nature in (
            ("Chèque", "Chèques - A&S", "paiement"),
            ("Virement", ZITOUNA, "paiement"),
            ("Chèque", "Chèques sans provision - A&S", "impaye"),
            ("Traite bancaire LC", "Traite Bancaire sans provision - A&S", "impaye"),
            ("Perte de paiement", "Perte de non paiement - A&S", "perte"),
            ("Dette non payée", "Livraison Aramex - A&S", "transporteur"),
            ("Dette non payée", "Dettes - A&S", "dette"),
            ("Espèces", "Dettes - A&S", "dette"),
            ("Retenue a la source vente", "Avance  impôt société - A&S", "retenue"),
            ("Avoir client", "Débiteurs - A&S", "avoir"),
            (None, None, "paiement"),
        ):
            with self.subTest(mode=mode, compte=compte):
                self.assertEqual(fp.nature_du_reglement(mode, compte), nature)


class TestRecapituler(TestCase):
    BASE = dict(debut="2026-01-01", commandes=1000, nombre_commandes=3, livre=900, nombre_livraisons=2, paiements=600)

    def _somme(self, recap):
        """Les lignes « + » et « − » aboutissent à la dette affichée ; « = » n'est qu'un sous-total."""
        total = 0.0
        for ligne in recap["lignes"]:
            self.assertGreaterEqual(ligne["montant"], 0)
            total += {"+": 1, "-": -1, "=": 0}[ligne["signe"]] * ligne["montant"]
        self.assertAlmostEqual(total, recap["reste"], places=3)
        return [ligne["code"] for ligne in recap["lignes"]]

    def test_periode_qui_explique_toute_la_dette(self):
        recap = fp.recapituler(reste=400, **self.BASE)
        self.assertEqual(self._somme(recap), ["commandes", "paiements"])
        self.assertEqual((recap["depuis"], recap["ecart"], recap["avant"], recap["reste"]), ("2026-01-01", 400.0, 0.0, 400.0))
        commandes = recap["lignes"][0]
        self.assertEqual((commandes["libelle"], commandes["signe"], commandes["montant"]),
                         ("Commandes validées (3)", "+", 1000.0))
        self.assertEqual(commandes["details"], [{"libelle": "Livré sur la période, TTC (2 bons de livraison)",
                                                 "montant": 900.0}])

    def test_paiements_toujours_affiches_et_detail_chez_nous(self):
        recap = fp.recapituler(reste=1000, **dict(self.BASE, paiements=0, nombre_livraisons=1))
        self.assertEqual(self._somme(recap), ["commandes", "paiements"])
        self.assertIn("(1 bon de livraison)", recap["lignes"][0]["details"][0]["libelle"])
        recap = fp.recapituler(reste=400, chez_nous=250, **self.BASE)
        self.assertEqual(recap["lignes"][1]["details"], [
            {"libelle": "dont encore chez nous, pas encore déposé à la banque", "montant": 250.0}])

    def test_retenues_avoirs_transporteur_et_avance_non_affectee(self):
        recap = fp.recapituler(reste=285, retenues=10, avoirs=20, transporteur=100, non_affecte=15,
                               avoir_disponible=42.5, **self.BASE)
        self.assertEqual(self._somme(recap), ["commandes", "paiements", "retenues", "avoirs", "transporteur", "non_affecte"])
        self.assertEqual([l["signe"] for l in recap["lignes"]], ["+", "-", "-", "-", "-", "+"])
        self.assertEqual(recap["avoir_disponible"], 42.5)
        self.assertEqual(fp.recapituler(reste=400, avoir_disponible=-3, **self.BASE)["avoir_disponible"], 0.0)

    def test_dette_d_avant_la_periode_sur_sa_propre_ligne(self):
        recap = fp.recapituler(reste=900, **self.BASE)
        self.assertEqual(self._somme(recap), ["commandes", "paiements", "ecart", "avant"])
        self.assertEqual((recap["ecart"], recap["avant"]), (400.0, 500.0))
        avant = recap["lignes"][-1]
        self.assertEqual((avant["signe"], avant["montant"], avant["libelle"]),
                         ("+", 500.0, "Reste dû sur vos commandes d’avant le 01/01/2026"))

    def test_avance_versee_avant_la_periode(self):
        recap = fp.recapituler(reste=100, **self.BASE)
        self.assertEqual(self._somme(recap), ["commandes", "paiements", "ecart", "avance"])
        avance = recap["lignes"][-1]
        self.assertEqual((avance["signe"], avance["montant"], avance["libelle"]),
                         ("-", 300.0, "Avance déjà versée avant le 01/01/2026"))

    def test_un_arrondi_n_est_pas_une_dette_d_avant(self):
        for reste, signe in ((400.75, "+"), (399.25, "-")):
            with self.subTest(reste=reste):
                recap = fp.recapituler(reste=reste, **self.BASE)
                self.assertEqual(self._somme(recap), ["commandes", "paiements", "regularisations"])
                self.assertEqual((recap["lignes"][-1]["signe"], recap["lignes"][-1]["montant"]), (signe, 0.75))
                self.assertEqual((recap["avant"], recap["ecart"]), (0.0, reste))
        # Au-delà d'un dinar, ce n'est plus un arrondi.
        self.assertEqual(self._somme(fp.recapituler(reste=401.5, **self.BASE))[-1], "avant")

    def test_perte_reconnue_dans_les_regularisations(self):
        recap = fp.recapituler(reste=350, regularisations=50, **self.BASE)
        self.assertEqual(self._somme(recap), ["commandes", "paiements", "regularisations"])
        self.assertEqual((recap["lignes"][-1]["signe"], recap["lignes"][-1]["montant"]), ("-", 50.0))


class TestRecapitulatifDuClient(TestCase):
    def setUp(self):
        self.client = "CLIENT-A"
        self.pieces = []
        for cible, retour in (("frappe.get_all", None), ("frappe.db.sql", None)):
            p = patch(cible, side_effect=self._get_all if cible.endswith("get_all") else self._sql)
            self.addCleanup(p.stop)
            p.start()
        p = patch.object(fp, "_ventilation_client", side_effect=lambda client: {"total": self.dette})
        self.addCleanup(p.stop)
        self.ventilation = p.start()
        p = patch("customization_app.avoir_client.credit_utilisable", return_value=12.5)
        self.addCleanup(p.stop)
        p.start()
        self.dette = 0.0

    @staticmethod
    def _piece(nom, mode, compte, montant, non_affecte=0):
        return frappe._dict(name=nom, mode_of_payment=mode, paid_to=compte, paid_amount=montant,
                            unallocated_amount=non_affecte)

    def _get_all(self, doctype, filters=None, **kwargs):
        self.assertEqual(doctype, "Payment Entry")
        self.assertEqual((filters["party_type"], filters["party"], filters["docstatus"], filters["payment_type"]),
                         ("Customer", self.client, 1, "Receive"))
        self.assertEqual(filters["posting_date"], ["between", [date(2026, 1, 1), JOUR]])
        self.assertEqual(kwargs["limit_page_length"], 0)       # toute la période, pas la liste bornée
        return self.pieces

    def _sql(self, requete, valeurs=None, as_dict=False):
        self.assertIn(self.client, valeurs)
        if "tabSales Order" in requete:
            return [frappe._dict(nombre=4, montant=5000)]
        if "tabDelivery Note" in requete:
            return [frappe._dict(nombre=3, montant=4500)]
        self.assertIn("tabJournal Entry", requete)
        self.assertEqual(valeurs[0], "Avoir client")
        return [[80]]

    def test_sommes_de_la_periode(self):
        cheque_impaye = "Chèques sans provision - A&S"
        self.pieces = [
            self._piece("P1", "Chèque", "Chèques - A&S", 1000),                      # encore chez nous
            self._piece("P2", "Virement", ZITOUNA, 2000, non_affecte=30),
            self._piece("P3", "Espèces", "Chèques - A&S", 5),                        # pas du papier : pas « chez nous »
            self._piece("P4", "Retenue a la source vente", "Avance  impôt société - A&S", 45),
            self._piece("P5", "Dette non payée", "Livraison Aramex - A&S", 300),
            self._piece("P6", "Dette non payée", "Dettes - A&S", 9999),              # échéancier : ignoré
            self._piece("P7", "Chèque", cheque_impaye, 700),                         # régularisé de 450
            self._piece("P8", "Chèque", cheque_impaye, 400),                         # passé en perte, rien de réglé
            self._piece("P9", "Avoir client", "Débiteurs - A&S", 20),
            self._piece("P10", "Perte de paiement", "Perte de non paiement - A&S", 60),
        ]
        self.dette = 5000 - (1000 + 2000 + 5 + 450) - 45 - (20 + 80) - 300 - (400 + 60) + 30
        recap = fp._recapitulatif(self.client, date(2026, 1, 1), JOUR, {"P7": 250.0, "P8": 400.0}, {"P8"})
        montants = {l["code"]: (l["signe"], l["montant"]) for l in recap["lignes"]}
        self.assertEqual(montants, {
            "commandes": ("+", 5000.0), "paiements": ("-", 3455.0), "retenues": ("-", 45.0), "avoirs": ("-", 100.0),
            "transporteur": ("-", 300.0), "regularisations": ("-", 460.0), "non_affecte": ("+", 30.0),
        })
        self.assertEqual(recap["lignes"][0]["details"][0]["montant"], 4500.0)
        self.assertEqual(recap["lignes"][1]["details"][0]["montant"], 1000.0)
        self.assertEqual((recap["reste"], recap["avant"], recap["avoir_disponible"]), (self.dette, 0.0, 12.5))

    def test_sans_dette_lisible_pas_de_recapitulatif(self):
        self.ventilation.side_effect = frappe.ValidationError("indisponible")
        self.assertIsNone(fp._recapitulatif(self.client, date(2026, 1, 1), JOUR, {}, set()))


class TestCommandesARegler(TestCase):
    def setUp(self):
        self.fiches = [
            frappe._dict(name="SO-2", transaction_date="2026-12-02", grand_total=500),
            frappe._dict(name="SO-1", transaction_date="2026-11-20", grand_total=1000),
            frappe._dict(name="SO-3", transaction_date="2026-12-05", grand_total=100),
        ]
        p = patch("frappe.get_all", side_effect=self._get_all)
        self.addCleanup(p.stop)
        self.get_all = p.start()

    def _get_all(self, doctype, filters=None, **kwargs):
        self.assertEqual(doctype, "Sales Order")
        self.assertEqual((filters["customer"], filters["docstatus"]), ("CLIENT-A", 1))
        return [f for f in self.fiches if f.name in filters["name"][1]]

    def test_total_regle_et_reste_par_commande(self):
        ventilation = {"commandes": [
            {"commande": "SO-1", "livree": 300, "non_livree": 0, "a_rapprocher": 50},
            {"commande": "SO-1", "livree": 25.5, "non_livree": 0, "a_rapprocher": 0},      # deux lignes : un seul reste
            {"commande": "SO-2", "livree": 0, "non_livree": 500, "a_rapprocher": 0},
            {"commande": "SO-3", "livree": 130, "non_livree": 0, "a_rapprocher": 0},       # frais ajoutés après coup
            {"commande": "SO-SOLDEE", "livree": 0, "non_livree": 0, "a_rapprocher": 0},
            {"commande": "SO-AUTRE-CLIENT", "livree": 77, "non_livree": 0, "a_rapprocher": 0},
            {"commande": None, "livree": 9, "non_livree": 0, "a_rapprocher": 0},
        ]}
        self.assertEqual(fp._commandes_a_regler("CLIENT-A", ventilation), [
            {"commande": "SO-1", "date": "2026-11-20", "total": 1000.0, "regle": 624.5, "reste": 375.5},
            {"commande": "SO-2", "date": "2026-12-02", "total": 500.0, "regle": 0.0, "reste": 500.0},
            {"commande": "SO-3", "date": "2026-12-05", "total": 100.0, "regle": 0.0, "reste": 130.0},
        ])

    def test_rien_a_regler_aucune_lecture(self):
        self.assertEqual(fp._commandes_a_regler("CLIENT-A", {"commandes": []}), [])
        self.assertEqual(fp._commandes_a_regler("CLIENT-A", {}), [])
        self.get_all.assert_not_called()
