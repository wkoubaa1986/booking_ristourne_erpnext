# -*- coding: utf-8 -*-
"""Messages de ristourne aux clients, SMS / e-mail (06/12/2026) — booking_ristourne.messages_ristourne.

Sa demande : « ajoute le paramétrage des SMS / e-mails dans l'UI Ristournes : aujourd'hui, annuelle et tout ».
"""
from __future__ import annotations

import inspect
import json
import os
import unittest
from unittest.mock import MagicMock, patch

import frappe

from booking_ristourne import messages_ristourne as M
from booking_ristourne import reglage_ristournes as G
from booking_ristourne import ristourne as R

ICI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestLeTexte(unittest.TestCase):
    def test_le_message_du_premier_janvier_n_a_pas_change(self):
        """Mot pour mot le SMS écrit en dur avant le 06/12/2026."""
        year, prev_year, montant_txt = 2027, 2026, "1 359.14 TND"
        ancien = (f"Bonne année {year} 🎉!\n"
                  f"Toute l’équipe AquaWorld & Servicing vous souhaite santé et réussite.\n"
                  f"Votre ristourne {prev_year} est de {montant_txt}. "
                  f"Elle sera utilisable en {year} selon vos conditions.")
        with patch.object(M, "_valeur", return_value=None), patch.object(M, "_nom", return_value="CFP"), \
                patch.object(M, "lien_fiche", return_value="L"), patch.object(M, "signature", return_value="S"):
            self.assertEqual(M.texte_annuel("CFP", 2027, 1359.137), ancien)

    def test_un_texte_regle_remplace_celui_d_origine(self):
        with patch.object(M, "_valeur", return_value="  Bonne annee {annee}, {nom_client} : {montant}.  "), \
                patch.object(M, "_nom", return_value="CFP"), patch.object(M, "lien_fiche", return_value="L"), \
                patch.object(M, "signature", return_value="S"):
            self.assertEqual(M.texte_annuel("X", 2027, 100), "Bonne annee 2027, CFP : 100.00 TND.")

    def test_une_balise_inconnue_reste_ecrite(self):
        self.assertEqual(M.rendre("A {x} {inconnue}", {"x": 1}), "A 1 {inconnue}")

    def test_une_ligne_sans_valeur_disparait(self):
        """Dernière tranche : pas de « Encore  DT… » ; pas de cagnotte : pas de « Disponible :  DT »."""
        modele = "Bonjour {nom},\nEncore {manque} DT pour {taux} %.\nDisponible en {annee} : {disponible} DT.\nFin"
        self.assertEqual(M.rendre(modele, {"nom": "A", "manque": "", "taux": "", "annee": 2026, "disponible": None}), "Bonjour A,\nFin")
        self.assertEqual(M.rendre(modele, {"nom": "A", "manque": "500", "taux": "5", "annee": 2026, "disponible": "0,000"}),
                         "Bonjour A,\nEncore 500 DT pour 5 %.\nDisponible en 2026 : 0,000 DT.\nFin")

    def test_le_cout_en_sms(self):
        self.assertEqual(M.analyser(""), {"caracteres": 0, "sms": 0, "hors_gsm": ""})
        self.assertEqual(M.analyser("a" * 160)["sms"], 1)
        self.assertEqual(M.analyser("a" * 161)["sms"], 2)
        self.assertEqual(M.analyser("a" * 70 + "ê"), {"caracteres": 71, "sms": 2, "hors_gsm": "ê"})
        self.assertEqual(M.analyser(M.DEFAUTS[M.SITUATION])["hors_gsm"], "")          # le texte proposé ne coûte pas triple

    def test_les_nombres_sans_espace_insecable(self):
        self.assertEqual((M.nombre(52183.4), M.nombre(1359.137, 3), M.nombre(0, 3)), ("52 183", "1 359,137", "0,000"))

    def test_la_page_de_l_e_mail_n_execute_rien(self):
        page = M.page_email("Bonjour <b>A</b>\n\n<script>x</script>")
        self.assertNotIn("<script>", page)
        self.assertEqual(page.count("<p "), 2)


class TestLeReglage(unittest.TestCase):
    def test_jamais_regle_le_sms_suit_l_ancien_interrupteur(self):
        for otp in (True, False):
            with patch.object(M, "_valeur", return_value=""), patch.object(R, "_sms_otp_enabled", return_value=otp):
                self.assertIs(M.annuel_sms_actif(), otp)

    def test_regle_il_ne_le_suit_plus(self):
        with patch.object(R, "_sms_otp_enabled", side_effect=AssertionError("pas lu")):
            with patch.object(M, "_valeur", return_value="Non"):
                self.assertFalse(M.annuel_sms_actif())
            with patch.object(M, "_valeur", return_value="Oui"):
                self.assertTrue(M.annuel_sms_actif())

    def test_l_e_mail_part_en_plus_du_sms_sauf_s_il_dit_non(self):
        """Sa règle du 07/12/2026 : « pour les trois, SMS et e-mail lorsque c'est possible »."""
        for valeur, attendu in ((None, True), ("", True), ("Oui", True), ("Non", False)):
            with patch.object(M, "_valeur", return_value=valeur):
                self.assertIs(M.annuel_email_actif(), attendu)

    def test_les_champs_du_reglage(self):
        with open(os.path.join(ICI, "fixtures", "doctype.json"), encoding="utf-8") as f:
            reglage = next(d for d in json.load(f) if d["name"] == M.REGLAGE)
        champs = {c["fieldname"]: c for c in reglage["fields"]}
        self.assertEqual(champs["rist_annuel_sms"]["options"], "\nOui\nNon")           # vide = jamais réglé
        self.assertEqual(champs["rist_annuel_email"]["options"], "\nOui\nNon")         # vide = oui, quand la fiche a une adresse
        for champ in M.CHAMPS.values():
            self.assertEqual(champs[champ]["fieldtype"], "Small Text")
        self.assertIn("sms_otp", champs)                                               # l'ancien interrupteur reste

    def test_enregistrer(self):
        en_base = {"rist_annuel_sms": "", "rist_annuel_email": "", "rist_annuel_texte": "", "rist_situation_texte": "vieux"}
        commentaire = MagicMock()
        with patch.object(frappe, "only_for"), patch.object(frappe.db, "get_single_value", side_effect=lambda d, c: en_base[c]), \
                patch.object(frappe.db, "set_single_value", side_effect=lambda d, c, v: en_base.__setitem__(c, v)) as pose, \
                patch.object(frappe, "get_doc", return_value=commentaire):
            r = G.regler_messages(json.dumps({"annuel_sms": 0, "annuel_email": 0, "annuel_texte": M.DEFAUTS[M.ANNUEL] + "  \n",
                                              "situation_texte": ""}))
        # Le texte d'origine n'est pas recopié en base : le message continuera de suivre le texte d'origine.
        self.assertEqual(en_base, {"rist_annuel_sms": "Non", "rist_annuel_email": "Non", "rist_annuel_texte": "", "rist_situation_texte": ""})
        self.assertEqual(len(r["change"]), 3)
        self.assertEqual(pose.call_count, 3)
        commentaire.insert.assert_called_once()

    def test_enregistrer_sans_rien_changer(self):
        en_base = {"rist_annuel_sms": "Oui", "rist_annuel_email": "Non", "rist_annuel_texte": "", "rist_situation_texte": ""}
        with patch.object(frappe, "only_for"), patch.object(frappe.db, "get_single_value", side_effect=lambda d, c: en_base[c]), \
                patch.object(frappe.db, "set_single_value", side_effect=AssertionError("rien n'est écrit")), \
                patch.object(frappe, "get_doc", side_effect=AssertionError("pas de trace")):
            self.assertEqual(G.regler_messages({"annuel_sms": 1, "annuel_email": 0, "annuel_texte": "", "situation_texte": ""}), {"change": []})

    def test_un_texte_trop_long_est_refuse(self):
        with patch.object(frappe, "only_for"), patch.object(frappe.db, "set_single_value", side_effect=AssertionError("rien n'est écrit")):
            with self.assertRaises(frappe.ValidationError):
                G.regler_messages({"annuel_texte": "a" * (G.TEXTE_MAX + 1)})


class TestLEnvoi(unittest.TestCase):
    def test_sur_le_dev_rien_ne_part(self):
        with patch.object(M, "simulation", return_value=True), patch.object(R, "_customer_phones", return_value=["21620000000"]), \
                patch.object(R, "_send_sms_via_settings", side_effect=AssertionError("aucun SMS")), \
                patch.object(M, "adresse_email", return_value="a@b.tn"), patch.object(frappe, "sendmail", side_effect=AssertionError("aucun e-mail")):
            sms, email = M.envoyer_sms("A", "x"), M.envoyer_email("A", "s", "x")
        self.assertTrue(sms["etat"].startswith("simulé") and email["etat"].startswith("simulé"))
        self.assertTrue(M.parti(sms) and M.parti(email))

    def test_le_garde_fou_est_celui_de_la_maison(self):
        with patch.object(frappe, "conf", frappe._dict(developer_mode=1)):
            self.assertTrue(M.simulation())
        with patch.object(frappe, "conf", frappe._dict(developer_mode=0)):
            self.assertFalse(M.simulation())
        with patch.object(frappe, "conf", frappe._dict(developer_mode=1, sms_groupe_reel_en_dev=1)):
            self.assertFalse(M.simulation())

    def test_sans_numero_sans_adresse(self):
        with patch.object(M, "simulation", return_value=False), patch.object(R, "_customer_phones", return_value=[]), \
                patch.object(M, "adresse_email", return_value=None), patch.object(frappe, "sendmail", side_effect=AssertionError("aucun e-mail")):
            sms, email = M.envoyer_sms("A", "x"), M.envoyer_email("A", "s", "x")
        self.assertEqual((sms["etat"], email["etat"]), ("pas de numéro sur la fiche", "pas d'e-mail sur la fiche"))
        self.assertFalse(M.parti(sms) or M.parti(email))

    def test_l_e_mail_part_avec_le_lien_ne_plus_recevoir(self):
        with patch.object(M, "simulation", return_value=False), patch.object(M, "adresse_email", return_value="a@b.tn"), \
                patch.object(frappe, "sendmail") as envoi:
            r = M.envoyer_email("A", "Sujet", "Bonjour")
        self.assertEqual(r, {"etat": "envoyé à a@b.tn", "adresse": "a@b.tn"})
        k = envoi.call_args.kwargs
        self.assertEqual((k["recipients"], k["reference_doctype"], k["reference_name"]), (["a@b.tn"], "Customer", "A"))
        self.assertTrue(k["unsubscribe_message"])

    def test_un_envoi_qui_echoue_ne_leve_pas(self):
        with patch.object(M, "simulation", return_value=False), patch.object(M, "adresse_email", return_value="a@b.tn"), \
                patch.object(frappe, "sendmail", side_effect=RuntimeError("panne")), patch.object(frappe, "log_error") as note:
            self.assertTrue(M.envoyer_email("A", "s", "x")["etat"].startswith("échec"))
        note.assert_called_once()

    def test_la_premiere_adresse_valable(self):
        with patch.object(frappe.db, "get_value", return_value="pas une adresse ; a@b.tn, c@d.tn"):
            self.assertEqual(M.adresse_email("A"), "a@b.tn")
        with patch.object(frappe.db, "get_value", return_value=None):
            self.assertIsNone(M.adresse_email("A"))


class TestLePremierJanvier(unittest.TestCase):
    def _lancer(self, sms, email, simule, numeros=("21620000000",)):
        doc = MagicMock()
        doc.name = "RA-1"
        with patch.object(R, "iter_customers", return_value=iter(["A"])), patch.object(R, "_normalize_customers_arg", return_value=None), \
                patch.object(R, "_get_default_company", return_value=None), patch.object(frappe.db, "commit"), \
                patch("booking_ristourne.comptes_lies.carte", return_value={}), \
                patch.object(R, "generate_ristourne_report", return_value={"paliers": [{"x": 1}], "mode": None}), \
                patch.object(frappe, "get_attr", return_value=lambda c, on_date=None: {"paliers": [{"x": 1}], "mode": None}), \
                patch.object(R, "_compute_prev_year_amount", return_value=(2750.0, [])), \
                patch.object(R, "_already_exists_active_for_year", return_value=False), patch.object(frappe, "new_doc", return_value=doc), \
                patch.object(M, "annuel_sms_actif", return_value=sms), patch.object(M, "annuel_email_actif", return_value=email), \
                patch.object(M, "simulation", return_value=simule), patch.object(M, "texte_annuel", return_value="TEXTE") as texte, \
                patch.object(R, "_customer_phones", return_value=list(numeros)), \
                patch.object(R, "_send_sms_via_settings", return_value=True) as envoi_sms, \
                patch.object(M, "envoyer_email", return_value={"etat": "envoyé à a@b.tn", "adresse": "a@b.tn"}) as envoi_email:
            r = R._generer_ristournes_actives(year=2027, dry_run=0)
        return r, envoi_sms, envoi_email, texte

    def test_comme_avant_un_sms_par_numero(self):
        r, sms, email, texte = self._lancer(sms=True, email=False, simule=False, numeros=("21620000000", "21650000000"))
        self.assertEqual([a.args for a in sms.call_args_list], [("21620000000", "TEXTE"), ("21650000000", "TEXTE")])
        texte.assert_called_once_with("A", 2027, 2750.0)
        email.assert_not_called()
        d = r["details"][0]
        self.assertEqual((d["action"], d["sms"]["status"], d["email"], r["sms_sent"], r["sms_otp_enabled"]), ("created_active", "sent", "disabled", 1, True))

    def test_sms_eteint_e_mail_allume(self):
        r, sms, email, _ = self._lancer(sms=False, email=True, simule=False)
        sms.assert_not_called()
        self.assertEqual(email.call_args.args[0], "A")
        self.assertEqual(email.call_args.args[2], "TEXTE")
        self.assertEqual((r["details"][0]["sms"], r["details"][0]["email"]["adresse"]), ("disabled", "a@b.tn"))

    def test_tout_eteint_aucun_texte_n_est_meme_prepare(self):
        r, sms, email, texte = self._lancer(sms=False, email=False, simule=False)
        sms.assert_not_called(), email.assert_not_called(), texte.assert_not_called()
        self.assertEqual(r["created"], 1)                                             # la cagnotte, elle, est créée

    def test_sur_le_dev_la_cagnotte_est_creee_mais_aucun_sms_ne_part(self):
        r, sms, _, _ = self._lancer(sms=True, email=False, simule=True)
        sms.assert_not_called()
        self.assertEqual((r["created"], r["sms_sent"], r["details"][0]["sms"]["status"]), (1, 0, "simulated"))


class TestSaSituationAUnClient(unittest.TestCase):
    def test_gardes_et_post(self):
        with patch.object(frappe, "only_for", side_effect=frappe.PermissionError) as garde, \
                patch.object(frappe.db, "exists", side_effect=AssertionError("rien n'est lu")), \
                patch.object(M, "envoyer_sms", side_effect=AssertionError("rien ne part")):
            for appel in (lambda: G.regler_messages("{}"), lambda: G.apercu_message("annuel", "x"), lambda: G.situation_client("A"),
                          lambda: G.envoyer_situation("A", "x", sms=1)):
                with self.assertRaises(frappe.PermissionError):
                    appel()
        self.assertEqual([a.args for a in garde.call_args_list], [(G.ECRITURE,)] * 4)
        for f in (G.regler_messages, G.apercu_message, G.envoyer_situation):
            self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[f], ["POST"], f.__name__)
            self.assertNotIn(f, frappe.guest_methods)
        self.assertNotIn(G.situation_client, frappe.guest_methods)

    def test_il_faut_un_texte_et_un_canal(self):
        with patch.object(frappe, "only_for"), patch.object(frappe.db, "exists", return_value=True), \
                patch.object(M, "envoyer_sms", side_effect=AssertionError("rien ne part")), \
                patch.object(M, "envoyer_email", side_effect=AssertionError("rien ne part")):
            for args in (("A", "  ", 1, 0), ("A", "Bonjour", 0, 0)):
                with self.assertRaises(frappe.ValidationError):
                    G.envoyer_situation(*args)

    def test_envoi_et_trace_sur_la_fiche(self):
        fiche = MagicMock()
        with patch.object(frappe, "only_for"), patch.object(frappe.db, "exists", return_value=True), patch.object(M, "simulation", return_value=False), \
                patch.object(M, "envoyer_sms", return_value={"etat": "envoyé à 1 numéro(s)", "numeros": 1}) as sms, \
                patch.object(M, "envoyer_email", side_effect=AssertionError("e-mail non demandé")), \
                patch.object(frappe, "get_doc", return_value=fiche):
            r = G.envoyer_situation("A", "Bonjour <b>A</b>\nFin  ", sms=1, email=0)
        sms.assert_called_once_with("A", "Bonjour <b>A</b>\nFin")
        self.assertEqual((r["parti"], r["resume"], r["email"]), (True, "SMS : envoyé à 1 numéro(s)", None))
        genre, contenu = fiche.add_comment.call_args.args
        self.assertEqual(genre, "Comment")                    # « Comment » : visible dans l'historique du client (« Info » ne l'est pas)
        self.assertIn("Bonjour &lt;b&gt;A&lt;/b&gt;<br>Fin", contenu)

    def test_rien_n_est_trace_si_rien_n_est_parti(self):
        with patch.object(frappe, "only_for"), patch.object(frappe.db, "exists", return_value=True), patch.object(M, "simulation", return_value=False), \
                patch.object(M, "envoyer_sms", return_value={"etat": "pas de numéro sur la fiche", "numeros": 0}), \
                patch.object(frappe, "get_doc", side_effect=AssertionError("pas de trace")):
            self.assertFalse(G.envoyer_situation("A", "Bonjour", sms=1)["parti"])

    def test_la_situation_dit_les_memes_chiffres_que_la_fiche(self):
        rapport = {"has_ristourne": True, "ristourne_name": "B", "total_ht": 52183.4, "ristourne": 1359.137, "mode": None}
        lignes = [{"montant_ht_minimum": "0", "montant_ht_maximum": "30000", "pourcentage_de_réduction": "0"},
                  {"montant_ht_minimum": "30000", "montant_ht_maximum": "70000", "pourcentage_de_réduction": "5"},
                  {"montant_ht_minimum": "70000", "montant_ht_maximum": G.MAX_ENREGISTRE, "pourcentage_de_réduction": "7"}]
        with patch.object(R, "generate_ristourne_report", return_value=rapport), patch.object(frappe, "get_all", return_value=lignes), \
                patch.object(R, "get_customer_ristourne_status", return_value={"has_active": True, "available_to_date": 50.2384}), \
                patch.object(M, "_nom", return_value="CFP"), patch.object(M, "lien_fiche", return_value="L"), \
                patch.object(M, "signature", return_value="S"):
            v = M.valeurs_situation("CFP", "2026-12-06")
        self.assertEqual((v["achats"], v["ristourne"], v["manque"], v["taux_suivant"], v["disponible"], v["annee_suivante"]),
                         ("52 183", "1 359,137", "17 817", "7", "50,238", 2027))
        self.assertEqual(v["gain_suivant"], "")               # par tranches : passer un palier ne fait gagner que sur la suite

    def test_avec_un_seuil_le_message_dit_combien_il_gagne(self):
        """« Avec seuil, ça dit combien il gagne dans le SMS ? » (07/12/2026) — STE TAURUS : 5 % sur tout dès 50 000 DT."""
        rapport = {"has_ristourne": True, "ristourne_name": "B", "total_ht": 45406.0, "ristourne": 0, "mode": R.MODE_TOUT}
        lignes = [{"montant_ht_minimum": "0", "montant_ht_maximum": "50000", "pourcentage_de_réduction": "0"},
                  {"montant_ht_minimum": "50000", "montant_ht_maximum": G.MAX_ENREGISTRE, "pourcentage_de_réduction": "5"}]
        with patch.object(R, "generate_ristourne_report", return_value=rapport), patch.object(frappe, "get_all", return_value=lignes), \
                patch.object(R, "get_customer_ristourne_status", return_value={"has_active": False}), \
                patch.object(M, "_nom", return_value="STE TAURUS"), patch.object(M, "lien_fiche", return_value="L"), \
                patch.object(M, "signature", return_value="S"), patch.object(M, "_valeur", return_value=None):
            v = M.valeurs_situation("STE TAURUS", "2026-12-07")
            texte = M.texte_situation("STE TAURUS", "2026-12-07")
        self.assertEqual((v["manque"], v["taux_suivant"], v["gain_suivant"]), ("4 594", "5", "2 500"))
        self.assertIn("Encore 4 594 DT d'achats pour passer a 5 %.\nVous aurez alors 2 500 DT de ristourne sur tous vos achats 2026.", texte)
        self.assertNotIn("Disponible", texte)

    def test_sans_bareme_ni_cagnotte_les_lignes_tombent(self):
        with patch.object(R, "generate_ristourne_report", return_value={"has_ristourne": False, "total_ht": 900, "ristourne": 0}), \
                patch.object(R, "get_customer_ristourne_status", return_value={"has_active": False}), \
                patch.object(M, "_nom", return_value="X"), patch.object(M, "lien_fiche", return_value="L"), \
                patch.object(M, "signature", return_value="S"), patch.object(M, "_valeur", return_value=None):
            texte = M.texte_situation("X", "2026-12-06")
        self.assertNotIn("Encore", texte)
        self.assertNotIn("Disponible", texte)
        self.assertIn("Vos achats 2026 : 900 DT HT.", texte)


class TestLaPage(unittest.TestCase):
    def test_le_bloc_des_messages(self):
        with open(os.path.join(ICI, "booking_ristourne", "page", "ristournes", "ristournes.js"), encoding="utf-8") as f:
            js = f.read()
        for attendu in ("Messages aux clients (SMS / e-mail)", "1er janvier : annonce de la cagnotte", "Sa situation à ce jour",
                        "Palier presque atteint", ".regler_messages", ".apercu_message", ".situation_client", ".envoyer_situation",
                        "rs_bloc_messages(e)", "Copie de test : rien ne part vraiment", "quand la fiche a une adresse",
                        'label: "Par e-mail", default: s.email ? 1 : 0'):
            self.assertIn(attendu, js)
        # Rien ne s'enregistre sans qu'il l'ait touché : la case SMS non réglée continue de suivre l'ancien interrupteur.
        self.assertIn("if (annuel && cint(v.sms) !== (m.sms ? 1 : 0)) valeurs.annuel_sms = cint(v.sms);", js)
        # Les textes viennent des clients et des réglages : jamais posés en HTML brut.
        self.assertIn('<div class="rs-msg">${rs_e(a.exemple)}</div>', js)
        self.assertIn('$aide.find(".rs-apercu").text(r.message.exemple)', js)

    def test_l_etat_porte_les_messages_et_le_calcul_du_premier_janvier_passe_par_le_reglage(self):
        self.assertIn('"messages": _messages(gains, annee)', inspect.getsource(G.etat))
        source = inspect.getsource(R._generer_ristournes_actives)
        self.assertIn("sms_allowed = messages_ristourne.annuel_sms_actif()", source)
        self.assertNotIn("Bonne année", source)                                     # plus de texte en dur


if __name__ == "__main__":
    unittest.main()
