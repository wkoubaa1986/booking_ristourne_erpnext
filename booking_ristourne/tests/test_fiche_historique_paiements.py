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
                 "avoir", "impaye", "enregistre"}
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
            frappe._dict(parent="PE-SECRET-1", reference_doctype="Sales Order", reference_name="SO-A"),
            frappe._dict(parent="PE-SECRET-1", reference_doctype="Sales Invoice", reference_name="SI-AUTRE-CLIENT"),
            frappe._dict(parent="PE-SECRET-2", reference_doctype="Sales Invoice", reference_name="SI-A"),
        ]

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
                            remarks="SECRET-REMARQUE")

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
        return [n for n in filters["name"][1] if n in ("SO-A", "SI-A")]

    def test_projection_minimale_et_etats(self):
        resultat = fp.historique("jeton-A")
        lignes = resultat["paiements"]
        self.assertEqual([l["etat"] for l in lignes], ["chez_nous", "banque", "depose_echeance", "recu", "impaye"])
        self.assertEqual(lignes[0], {
            "date": "2026-12-20", "mode": "Chèque", "montant": 1200.0, "reference": "4001056",
            "echeance": "2026-12-28", "etat": "chez_nous", "libelle_etat": fp.LIBELLES_ETAT["chez_nous"],
            "date_etat": "2026-12-28", "famille": "chez_nous", "documents": ["SO-A"],
        })
        self.assertEqual(lignes[1]["reference"], None)           # référence d'un virement : interne
        self.assertEqual(lignes[1]["documents"], ["SI-A"])
        self.assertEqual((lignes[2]["mode"], lignes[2]["date_etat"]), ("Traite", "2027-01-31"))
        self.assertEqual(resultat["depuis"], "2026-01-01")
        self.assertFalse(resultat["tronque"])
        brut = json.dumps(resultat, ensure_ascii=False)
        for secret in ("SECRET", "PE-", "AUTRE-CLIENT", "Dettes", "Perte", " - A&S"):
            self.assertNotIn(secret, brut)

    def test_totaux_distinguent_banque_et_chez_nous(self):
        totaux = fp.historique("jeton-A")["totaux"]
        self.assertEqual(totaux, {"total": 4741.6, "banque": 3500.5, "chez_nous": 1200.0, "nombre_chez_nous": 1})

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
