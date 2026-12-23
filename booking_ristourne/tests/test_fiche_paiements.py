"""Projection du portail : isolation par jeton, règles natives, aucune écriture."""
from copy import deepcopy
from datetime import datetime
import inspect
import json
from unittest import TestCase
from unittest.mock import MagicMock, patch

import frappe

from booking_ristourne import fiche_paiements as fp
from customization_app import plafonds_b2b, politique_paiement as pp


class TestFichePaiements(TestCase):
    def setUp(self):
        self.client = "CLIENT-A"
        self.groupe = "Compte Pro"
        self.instant = datetime(2026, 12, 8, 10, 30)
        self.rules = {"groupes": {"Compte Pro": {"jours_dette": 60, "jours_echeance": 100}},
                      "defaut": None,
                      "accords": {self.client: {"jours_dette": 45, "jours_echeance": 90,
                                               "valable_jusqu_au": "2026-10-31",
                                               "remarque": "SECRET-ACCORD", "accorde_par": "SECRET-AUTEUR"}}}
        self.ventilation = {
            "commande": "SO-A", "client": self.client, "total": 800.0, "livree": 500.0,
            "non_livree": 100.0, "a_rapprocher": 200.0, "anomalies": ["SECRET-ANOMALIE"],
            "livraisons": [
                {"bl": "BL-A1", "jour": "2026-10-01", "montant": 400,
                 "piece": "SECRET-PAYMENT", "nature": "Dette", "methode": "fifo", "preuve": "SECRET-PREUVE"},
                {"bl": "BL-A2", "jour": "2026-12-01", "montant": 100,
                 "piece": "SECRET-PAYMENT-2", "nature": "Dette", "methode": "fifo", "preuve": "SECRET-PREUVE"},
            ],
        }
        pp._situation_ventilee(self.ventilation, {"groupe": self.groupe}, self.rules, self.instant.date())
        self.cagnotte = {
            "ok": True, "customer": self.client, "year": 2026, "has_active": True,
            "annual_amount": 300, "accrued_to_date": 270.342, "used_total": 225.285,
            "available_to_date": 45.057, "active_doc": "SECRET-RISTOURNE",
            "used_rows": [{"sales_order": "SECRET-AUTRE-COMPTE", "applied_amount": 225.285}],
        }
        self.cache = MagicMock()
        self.cache.get_value.side_effect = lambda key: {"session_token_jeton-A": self.client}.get(key)
        self._patch("frappe.cache", return_value=self.cache)
        self.allowed = self._patch("booking_ristourne.ristourne._is_fiche_client_allowed", return_value=True)
        self.db_get = self._patch("frappe.db.get_value", side_effect=self._fiche)
        self.get_all = self._patch("frappe.get_all", side_effect=self._references)
        self.etat = self._patch_object(plafonds_b2b, "etat_client", side_effect=self._etat)
        self.relance = self._patch_object(fp.api, "get_relance_clients", side_effect=self._relance)
        self._patch_object(pp, "regles", side_effect=lambda: self.rules)
        self.ristourne = self._patch_object(fp.ristourne, "get_customer_ristourne_status", side_effect=lambda client: self.cagnotte)
        self._patch_object(fp, "now_datetime", return_value=self.instant)

    def _patch(self, *args, **kwargs):
        p = patch(*args, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def _patch_object(self, obj, name, **kwargs):
        p = patch.object(obj, name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def _fiche(self, doctype, client, fields, **kwargs):
        self.assertEqual((doctype, client), ("Customer", self.client))
        self.assertEqual(fields, ["name", "customer_name", "customer_group"])
        return frappe._dict(name=client, customer_name="Client exemple", customer_group=self.groupe)

    def _etat(self, client, **kwargs):
        self.assertEqual(client, self.client)
        self.assertEqual(kwargs, {"aujourdhui": self.instant.date(), "actualiser": True})
        if self.groupe not in plafonds_b2b.PALIERS:
            return None
        return plafonds_b2b.calculer_ligne(
            {"name": self.client, "customer_name": "SECRET-NOM", "customer_group": self.groupe},
            750, 1500, 60, self.ventilation,
            {"remarque": "SECRET-PLAFOND", "modified_by": "SECRET-ADMIN"},
        )

    def _relance(self, **kwargs):
        self.assertEqual(kwargs, {"search": self.client})
        return {"clients": [
            {"customer": "SECRET-AUTRE-CLIENT", "dette_livree": {"livree": 9999}},
            {"customer": self.client, "dette_livree": self.ventilation},
        ]}

    def _references(self, doctype, filters, pluck, limit_page_length):
        self.assertEqual(filters["customer"], self.client)
        self.assertEqual(pluck, "name")
        self.assertEqual(limit_page_length, 0)
        self.assertIn(doctype, ("Delivery Note", "Sales Order"))
        return filters["name"][1]

    def test_authentification_absente_invalide_ou_expiree_avant_les_lectures(self):
        for token in (None, "", "invalide", "expire"):
            with self.subTest(token=token), self.assertRaises(frappe.AuthenticationError):
                fp.situation(token)
        self.db_get.assert_not_called()
        self.etat.assert_not_called()
        self.relance.assert_not_called()
        self.ristourne.assert_not_called()

    def test_acces_revoque_avant_les_donnees_financieres(self):
        self.allowed.return_value = False
        with self.assertRaises(frappe.PermissionError):
            fp.situation("jeton-A")
        self.etat.assert_not_called()
        self.relance.assert_not_called()
        self.ristourne.assert_not_called()

    def test_client_non_selectable_et_post_seulement(self):
        self.assertEqual(list(inspect.signature(fp.situation).parameters), ["token"])
        self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[fp.situation], ["POST"])
        self.assertIn(fp.situation, frappe.guest_methods)
        with self.assertRaises(TypeError):
            fp.situation("jeton-A", customer="SECRET-AUTRE-CLIENT")

    def test_client_du_token_uniquement_et_projection_minimale(self):
        result = fp.situation("jeton-A")
        self.allowed.assert_called_once_with(self.client)
        self.ristourne.assert_called_once_with(self.client)
        self.assertEqual(set(result), {"mis_a_jour", "devise", "client", "groupe", "plafond", "conditions", "dette", "livraisons", "commandes", "ristourne"})
        self.assertEqual(result["client"], {"nom": "Client exemple"})
        self.assertEqual(set(result["plafond"]), {"montant", "dette_livree", "disponible", "taux_utilisation", "etat", "atteint", "depasse"})
        self.assertEqual(set(result["conditions"]), {"jours_sans_papier", "jours_banque", "accord_personnalise", "valable_jusqu_au", "depart", "especes", "profil", "libelle_profil", "type_profil", "depart_delai", "delais_tranches"})
        self.assertEqual(set(result["dette"]), {"livree", "non_livree", "en_verification", "total"})
        self.assertEqual(set(result["ristourne"]), {"active", "annee", "montant_annuel", "disponible", "utilisee", "utilisation_suspendue", "annonce"})
        for ligne in result["livraisons"]:
            self.assertEqual(set(ligne), {"bl", "commande", "commandes", "livree_le", "montant", "limite_sans_papier", "limite_banque", "etat", "retard", "profil", "libelle_profil", "type_profil", "depart_delai", "delais_tranches", "date_base_echeances", "echeances", "echeances_fiables", "motif_echeances"})
        self.assertNotIn("SECRET", json.dumps(result))
        self.assertEqual(result["mis_a_jour"], "2026-12-08 10:30:00")

    def test_plafond_atteint_conserve_disponible_et_annonce_regularisation(self):
        result = fp.situation("jeton-A")
        self.assertEqual(result["plafond"]["montant"], 500)
        self.assertEqual(result["plafond"]["taux_utilisation"], 100)
        self.assertTrue(result["plafond"]["atteint"])
        self.assertFalse(result["plafond"]["depasse"])
        self.assertEqual(result["ristourne"]["disponible"], 45.057)
        self.assertEqual(result["ristourne"]["utilisee"], 225.285)
        self.assertTrue(result["ristourne"]["utilisation_suspendue"])
        self.assertEqual(result["ristourne"]["annonce"], fp.ANNONCE_SUSPENSION)
        self.assertEqual(result["dette"], {"livree": 500, "non_livree": 100, "en_verification": 200, "total": 800})

    def test_retour_sous_plafond_retablit_usage_sans_changer_cagnotte(self):
        self.ventilation["livree"] -= 1
        self.ventilation["total"] -= 1
        self.ventilation["livraisons"][0]["montant"] -= 1
        result = fp.situation("jeton-A")
        self.assertFalse(result["ristourne"]["utilisation_suspendue"])
        self.assertEqual(result["ristourne"]["annonce"], "")
        self.assertEqual(result["ristourne"]["disponible"], 45.057)
        self.assertEqual(result["plafond"]["disponible"], 1)

    def test_zero_plafond_zero_dette_ne_suspend_pas(self):
        self.ventilation.update(total=0, livree=0, non_livree=0, a_rapprocher=0, livraisons=[])
        self.etat.side_effect = lambda *a, **k: plafonds_b2b.calculer_ligne(
            {"name": self.client, "customer_group": self.groupe}, 0, 0, 60, self.ventilation
        )
        result = fp.situation("jeton-A")
        self.assertEqual(result["plafond"]["montant"], 0)
        self.assertIsNone(result["plafond"]["taux_utilisation"])
        self.assertFalse(result["ristourne"]["utilisation_suspendue"])

    def test_zero_plafond_dette_positive_suspend(self):
        self.etat.side_effect = lambda *a, **k: plafonds_b2b.calculer_ligne(
            {"name": self.client, "customer_group": self.groupe}, 0, 0, 60, self.ventilation
        )
        result = fp.situation("jeton-A")
        self.assertTrue(result["ristourne"]["utilisation_suspendue"])
        self.assertEqual(result["ristourne"]["disponible"], 45.057)

    def test_accord_de_chaque_bl_et_conditions_des_prochaines_livraisons(self):
        result = fp.situation("jeton-A")
        ancien, recent = result["livraisons"]
        self.assertEqual((ancien["livree_le"], ancien["limite_sans_papier"], ancien["limite_banque"]),
                         ("2026-10-01", "2026-11-15", "2026-12-30"))
        self.assertEqual((recent["livree_le"], recent["limite_sans_papier"], recent["limite_banque"]),
                         ("2026-12-01", "2027-01-30", "2027-03-11"))
        self.assertEqual(ancien["retard"], 23)
        self.assertEqual(recent["etat"], "delai")
        self.assertEqual(result["conditions"]["jours_sans_papier"], 60)
        self.assertEqual(result["conditions"]["jours_banque"], 100)
        self.assertFalse(result["conditions"]["accord_personnalise"])
        self.rules["accords"][self.client]["valable_jusqu_au"] = "2026-12-31"
        result = fp.situation("jeton-A")
        self.assertTrue(result["conditions"]["accord_personnalise"])
        self.assertEqual(result["conditions"]["jours_sans_papier"], 45)
        self.assertEqual(result["conditions"]["valable_jusqu_au"], "2026-12-31")

    def test_hors_b2b_sans_regle_ne_cree_pas_un_plafond_zero(self):
        self.groupe = "Particulier"
        self.rules["accords"] = {}
        for lot in self.ventilation["livraisons"]:
            lot["situation"] = None
        result = fp.situation("jeton-A")
        self.assertIsNone(result["plafond"])
        self.assertIsNone(result["conditions"])
        self.assertFalse(result["ristourne"]["utilisation_suspendue"])
        self.assertEqual(result["ristourne"]["disponible"], 45.057)
        self.assertTrue(all(l["etat"] == "sans_regle" and l["limite_banque"] is None for l in result["livraisons"]))

    def test_credit_non_affecte_reste_en_verification_sans_faux_bl(self):
        self.ventilation.update(total=300, livree=0, non_livree=0, a_rapprocher=300, livraisons=[])
        result = fp.situation("jeton-A")
        self.assertEqual(result["dette"], {"livree": 0, "non_livree": 0, "en_verification": 300, "total": 300})
        self.assertEqual(result["livraisons"], [])
        self.assertFalse(result["ristourne"]["utilisation_suspendue"])

    def test_date_absente_ne_devient_pas_aujourdhui(self):
        lot = self.ventilation["livraisons"][0]
        lot["jour"], lot["situation"] = None, None
        result = fp.situation("jeton-A")
        ligne = next(l for l in result["livraisons"] if l["bl"] == lot["bl"])
        self.assertIsNone(ligne["livree_le"])
        self.assertIsNone(ligne["limite_sans_papier"])
        self.assertIsNone(ligne["limite_banque"])
        self.assertEqual(ligne["etat"], "a_verifier")

    def test_bl_ou_commande_autre_client_ne_sont_jamais_exposes(self):
        for doc in ("Delivery Note", "Sales Order"):
            with self.subTest(doctype=doc):
                self.get_all.side_effect = lambda doctype, **kw: [] if doctype == doc else self._references(doctype, **kw)
                with self.assertRaisesRegex(frappe.ValidationError, "momentanément indisponible"):
                    fp.situation("jeton-A")

    def test_aucune_troncature_des_livraisons(self):
        original = deepcopy(self.ventilation["livraisons"][0])
        self.ventilation["livraisons"] = [dict(original, bl=f"BL-{i:04}", montant=1) for i in range(501)]
        self.ventilation.update(livree=501, total=801)
        result = fp.situation("jeton-A")
        self.assertEqual(len(result["livraisons"]), 501)
        self.assertEqual(sum(l["montant"] for l in result["livraisons"]), 501)

    def test_source_incomplete_ou_divergente_echoue_sans_inventer_zero(self):
        self.relance.side_effect = lambda **kwargs: {"clients": [{"customer": self.client}]}
        with self.assertRaisesRegex(frappe.ValidationError, "momentanément indisponible"):
            fp.situation("jeton-A")
        self.relance.side_effect = lambda **kwargs: {"clients": []}
        with self.assertRaisesRegex(frappe.ValidationError, "momentanément indisponible"):
            fp.situation("jeton-A")
        self.relance.side_effect = self._relance
        self.ventilation["livraisons"][0]["montant"] -= 10
        with self.assertRaisesRegex(frappe.ValidationError, "momentanément indisponible"):
            fp.situation("jeton-A")

    def _passer_en_tiers(self, fiable=True):
        self.rules["accords"] = {}
        self.rules["groupes"][self.groupe]["profil_paiement"] = "tiers_livraison"
        self.ventilation.update(total=600, livree=600, non_livree=0, a_rapprocher=0,
            bases_echeances={"BL-A1": {"montant_initial": 900, "jour": "2026-10-01", "fiable": fiable,
                                       "SECRET-PREUVE": "SECRET"}},
            livraisons=[{"bl": "BL-A1", "jour": "2026-10-01", "montant": 600, "piece": "SECRET-PE"}])
        pp._situation_ventilee(self.ventilation, {"groupe": self.groupe}, self.rules, self.instant.date())

    def test_tiers_publiques_conservent_dette_et_ne_promettent_pas_un_encaissement(self):
        self._passer_en_tiers()
        result = fp.situation("jeton-A")
        self.assertEqual(result["conditions"]["type_profil"], "tiers")
        self.assertEqual(result["conditions"]["delais_tranches"], [30, 60, 90])
        self.assertIsNone(result["conditions"]["jours_sans_papier"])
        self.assertIsNone(result["conditions"]["jours_banque"])
        ligne = result["livraisons"][0]
        self.assertEqual(ligne["montant"], 600)
        self.assertEqual(ligne["commandes"], ["SO-A"])
        self.assertEqual([e["montant_restant"] for e in ligne["echeances"]], [0, 300, 300])
        self.assertEqual([e["etat"] for e in ligne["echeances"]], ["couverte", "hors", "delai"])
        self.assertIsNone(ligne["limite_sans_papier"])
        self.assertIsNone(ligne["limite_banque"])
        self.assertEqual(set(ligne["echeances"][0]), {"numero", "limite", "montant_initial", "montant_restant", "etat", "retard"})
        self.assertNotIn("SECRET", json.dumps(result))

    def test_tiers_non_rapproches_restent_null_et_non_zero(self):
        self._passer_en_tiers(fiable=False)
        result = fp.situation("jeton-A")
        ligne = result["livraisons"][0]
        self.assertEqual(ligne["type_profil"], "tiers")
        self.assertFalse(ligne["echeances_fiables"])
        self.assertEqual(ligne["etat"], "a_rapprocher")
        self.assertTrue(all(e["montant_restant"] is None for e in ligne["echeances"]))
        self.assertEqual(result["dette"]["livree"], 600)

    def test_bl_multi_commandes_reste_unique_sans_tripler_le_montant(self):
        self._passer_en_tiers()
        source = self.ventilation["livraisons"][0]
        second = deepcopy(source)
        second["commande"] = "SO-B"
        self.ventilation["livraisons"].append(second)
        self.ventilation.update(total=1200, livree=1200)
        result = fp.situation("jeton-A")
        self.assertEqual(len(result["livraisons"]), 1)
        ligne = result["livraisons"][0]
        self.assertEqual(ligne["montant"], 1200)
        self.assertEqual(ligne["commandes"], ["SO-A", "SO-B"])
        self.assertIsNone(ligne["commande"])
        self.assertEqual([e["montant_restant"] for e in ligne["echeances"]], [0, 600, 600])

    def test_lecture_sans_ecriture_ni_trace(self):
        with patch("frappe.db.commit") as commit, patch("frappe.db.set_value") as update, \
             patch("frappe.get_doc") as get_doc, patch("frappe.log_error") as log_error, \
             patch("booking_ristourne.catalogue_client._tracer") as tracer:
            fp.situation("jeton-A")
        for mocked in (commit, update, get_doc, log_error, tracer):
            mocked.assert_not_called()
        self.cache.set_value.assert_not_called()
        self.cache.delete_value.assert_not_called()

