# -*- coding: utf-8 -*-
"""Les messages de ristourne envoyés aux clients, par SMS et par e-mail (06/12/2026).

Sa demande : « ajoute le paramétrage des SMS / e-mails dans l'UI Ristournes : aujourd'hui, annuelle et tout ».

Deux messages vivent ici, réglés depuis la page Ristournes (bloc « Messages aux clients ») :
  - ANNUEL — le 1er janvier, quand la cagnotte du client est créée. Il existait déjà, écrit en dur dans
    `ristourne._generer_ristournes_actives`, par SMS seulement, sans réglage. Par défaut RIEN ne change : même texte,
    envoyé si « Envoyer OTP par SMS » est coché (son ancien interrupteur). L'e-mail part EN PLUS du SMS quand la fiche
    du client porte une adresse (sa règle du 07/12/2026 : « SMS et e-mail lorsque c'est possible ») ; réglable.
  - SITUATION À CE JOUR — où en est le client aujourd'hui (achats, ristourne gagnée, ce qui manque, disponible).
    Jamais automatique : il part d'un clic sur la ligne d'un client, après aperçu.

(Le troisième, « palier presque atteint », appartient aux relances des pros de customization_app : la page y renvoie.)

RÈGLE DE RENDU : une balise inconnue reste écrite ; une LIGNE qui porte une balise sans valeur disparaît en entier
(pas de « Encore  DT… » quand le client est à la dernière tranche, pas de « Disponible :  DT » sans cagnotte).

⛔ DEV : la base de dev porte les vrais numéros et les vraies adresses. En developer_mode rien ne part : l'envoi est
simulé et le dit.
"""
from __future__ import annotations

import math
import re

import frappe
from frappe.utils import cint, escape_html, flt, getdate, nowdate

REGLAGE = "AquaWorld Settings"
ANNUEL, SITUATION = "annuel", "situation"
CHAMPS = {ANNUEL: "rist_annuel_texte", SITUATION: "rist_situation_texte"}

DEFAUTS = {
    # Mot pour mot le SMS d'avant le 06/12/2026.
    ANNUEL: "Bonne année {annee} 🎉!\n"
            "Toute l’équipe AquaWorld & Servicing vous souhaite santé et réussite.\n"
            "Votre ristourne {annee_precedente} est de {montant}. Elle sera utilisable en {annee} selon vos conditions.",
    # Sans accent hors é è à ù : un seul caractère hors alphabet GSM triple le prix du SMS.
    SITUATION: "Bonjour {nom_client},\n"
               "Vos achats {annee} : {achats} DT HT. Ristourne gagnee a ce jour : {ristourne} DT, utilisable en {annee_suivante}.\n"
               "Encore {manque} DT d'achats pour passer a {taux_suivant} %.\n"
               # Barème « sur tout le montant » seulement (la ligne tombe sinon) : ce qu'il aura gagné au seuil.
               "Vous aurez alors {gain_suivant} DT de ristourne sur tous vos achats {annee}.\n"
               "Disponible aujourd'hui sur votre ristourne {annee} : {disponible} DT.\n"
               "Votre fiche : {lien_fiche}\n"
               "{signature}",
}
BALISES = {
    ANNUEL: "{nom_client} {annee} {annee_precedente} {montant} {lien_fiche} {signature}",
    SITUATION: "{nom_client} {annee} {annee_suivante} {achats} {ristourne} {taux} {manque} {taux_suivant} {gain_suivant} {disponible} {lien_fiche} {signature}",
}
SUJETS = {ANNUEL: "Votre ristourne {annee_precedente} — Aqua World", SITUATION: "Votre ristourne à ce jour — Aqua World"}

_BALISE = re.compile(r"\{(\w+)\}")
GSM = set("@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿"
          "abcdefghijklmnopqrstuvwxyzäöñüà^{}\\[~]|€")


# ---------------------------------------------------------------------------
# Pur
# ---------------------------------------------------------------------------

def rendre(modele: str, valeurs: dict) -> str:
    """Remplace les balises ligne par ligne. Une balise inconnue reste écrite ; une ligne qui porte une balise sans
    valeur est retirée en entier."""
    def vide(v):
        return v is None or (isinstance(v, str) and not v.strip())
    lignes = []
    for ligne in (modele or "").split("\n"):
        noms = [n for n in _BALISE.findall(ligne) if n in valeurs]
        if any(vide(valeurs[n]) for n in noms):
            continue
        lignes.append(_BALISE.sub(lambda m: str(valeurs[m.group(1)]) if m.group(1) in valeurs else m.group(0), ligne))
    return "\n".join(lignes)


def analyser(texte: str) -> dict:
    """Ce que coûte un SMS : un caractère hors alphabet GSM (émoji, ’, ê…) le fait compter par 67 au lieu de 153."""
    texte = texte or ""
    hors = sorted({c for c in texte if c not in GSM})
    n = len(texte)
    if hors:
        sms = 1 if n <= 70 else math.ceil(n / 67)
    else:
        sms = 1 if n <= 160 else math.ceil(n / 153)
    return {"caracteres": n, "sms": sms if n else 0, "hors_gsm": "".join(hors)}


def nombre(v, decimales: int = 0) -> str:
    """12 345 ou 1 359,137 — sans espace insécable (hors alphabet GSM)."""
    texte = f"{flt(v):,.{decimales}f}".replace(",", " ")
    return texte.replace(".", ",") if decimales else texte


def page_email(texte: str) -> str:
    """Le même texte, en page simple lisible sur téléphone."""
    corps = "".join('<p style="margin:0 0 12px">%s</p>' % escape_html(l) for l in (texte or "").split("\n") if l.strip())
    return ('<div style="max-width:520px;margin:0 auto;font-family:Arial,Helvetica,sans-serif;font-size:15px;line-height:1.5;'
            'color:#1f2937">%s</div>' % corps)


# ---------------------------------------------------------------------------
# Réglages
# ---------------------------------------------------------------------------

def _valeur(champ: str):
    try:
        return frappe.db.get_single_value(REGLAGE, champ)
    except Exception:
        return None


def modele(quoi: str) -> str:
    """Le texte en vigueur : celui du réglage s'il est rempli, sinon le texte d'origine."""
    return (_valeur(CHAMPS[quoi]) or "").strip() or DEFAUTS[quoi]


def annuel_sms_actif() -> bool:
    """« Oui » / « Non » sur la page ; jamais réglé = comme avant : l'interrupteur « Envoyer OTP par SMS »."""
    choix = (_valeur("rist_annuel_sms") or "").strip()
    if choix in ("Oui", "Non"):
        return choix == "Oui"
    from booking_ristourne import ristourne as R

    return bool(R._sms_otp_enabled())


def annuel_email_actif() -> bool:
    """Sa règle du 07/12/2026 : « SMS et e-mail lorsque c'est possible ». L'e-mail part donc en plus du SMS dès que la
    fiche du client porte une adresse, sauf s'il a choisi « Non » sur la page."""
    return (_valeur("rist_annuel_email") or "").strip() != "Non"


def simulation() -> bool:
    """Le même garde-fou que les autres envois de la maison : simulé en developer_mode, sauf
    `sms_groupe_reel_en_dev` posé dans site_config.json."""
    return bool(cint(frappe.conf.get("developer_mode"))) and not cint(frappe.conf.get("sms_groupe_reel_en_dev"))


def signature() -> str:
    try:
        from customization_app import modeles_sms

        return modeles_sms.textes().get("signature") or "Aqua World"
    except Exception:
        return "Aqua World"


def lien_fiche() -> str:
    """Le lien de la fiche du client : celui des relances des pros (réglable dans Clients B2B), sinon la page de
    connexion de la fiche."""
    try:
        from customization_app import relances_pro

        return relances_pro.lien_fiche(relances_pro.reglages())
    except Exception:
        return frappe.utils.get_url("/client_login").replace("http://", "https://", 1)


def refuse_les_sms(client: str) -> bool:
    """Le client a dit « Non » aux SMS de relance (case des listes d'appel). L'écran le signale avant un envoi."""
    try:
        return (frappe.db.has_column("Customer", "custom_envoi_sms")
                and frappe.db.get_value("Customer", client, "custom_envoi_sms") == "Non")
    except Exception:
        return False


def _nom(client: str) -> str:
    return frappe.db.get_value("Customer", client, "customer_name") or client


# ---------------------------------------------------------------------------
# Les textes
# ---------------------------------------------------------------------------

def texte_annuel(client: str, annee: int, montant: float) -> str:
    from booking_ristourne.ristourne import _format_tnd

    return rendre(modele(ANNUEL), {"nom_client": _nom(client), "annee": annee, "annee_precedente": annee - 1,
                                   "montant": _format_tnd(montant), "lien_fiche": lien_fiche(), "signature": signature()})


def valeurs_situation(client: str, aujourdhui=None) -> dict:
    """Où en est le client aujourd'hui — les mêmes chiffres que sa fiche et que la page Ristournes (comptes liés
    compris : achats et cagnotte sont ceux de tous ses comptes)."""
    from booking_ristourne import reglage_ristournes as G
    from booking_ristourne import ristourne as R

    jour = getdate(aujourdhui or nowdate())
    rapport = R.generate_ristourne_report(client)
    total = flt(rapport.get("total_ht"))
    v = {"nom_client": _nom(client), "annee": jour.year, "annee_suivante": jour.year + 1, "achats": nombre(total),
         "ristourne": nombre(rapport.get("ristourne"), 3), "taux": "", "manque": "", "taux_suivant": "", "gain_suivant": "",
         "disponible": "",
         "lien_fiche": lien_fiche(), "signature": signature(), "a_un_bareme": bool(rapport.get("has_ristourne"))}
    if rapport.get("has_ristourne"):
        lignes = frappe.get_all(G.PALIER, filters={"parent": rapport["ristourne_name"]},
                                fields=["montant_ht_minimum", "montant_ht_maximum", "pourcentage_de_réduction"])
        c = G.calcul(total, G.lire_paliers(lignes), rapport.get("mode"))
        v["taux"] = nombre(c.get("taux_tranche"), 2).replace(",00", "") if c.get("taux_tranche") else ""
        if c.get("manque") is not None:
            v["manque"] = nombre(round(flt(c["manque"])))            # arrondi comme la page et la fiche du client
            v["taux_suivant"] = nombre(c.get("taux_suivant"), 2).replace(",00", "")
            # « Avec seuil, ça dit combien il gagne ? » (07/12/2026) : sur tout le montant, au seuil le taux porte sur
            # tous les achats. Par tranches, passer un palier ne fait gagner que sur la suite : rien à annoncer.
            if G.mode_valide(rapport.get("mode")) == R.MODE_TOUT:
                v["gain_suivant"] = nombre(round((total + flt(c["manque"])) * flt(c.get("taux_suivant")) / 100.0))
    etat = R.get_customer_ristourne_status(client)
    if etat.get("has_active"):
        v["disponible"] = nombre(max(0.0, flt(etat.get("available_to_date"))), 3)
    return v


def texte_situation(client: str, aujourdhui=None) -> str:
    valeurs = valeurs_situation(client, aujourdhui)
    return rendre(modele(SITUATION), valeurs)


# ---------------------------------------------------------------------------
# Envoi
# ---------------------------------------------------------------------------

def envoyer_sms(client: str, texte: str) -> dict:
    """À tous les numéros de « Liste Telephone ». Ne lève jamais."""
    from booking_ristourne import ristourne as R

    numeros = R._customer_phones(client)
    if not numeros:
        return {"etat": "pas de numéro sur la fiche", "numeros": 0}
    if simulation():
        return {"etat": "simulé (dev) vers %d numéro(s)" % len(numeros), "numeros": len(numeros)}
    try:
        try:                                                # la passerelle vérifiée de la maison : un refus se voit
            from customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms import envoyer_sms_verifie
        except Exception:
            envoyer_sms_verifie = None
        if envoyer_sms_verifie:
            for n in numeros:
                envoyer_sms_verifie(n, texte, tentatives=2)
            tous = True
        else:
            tous = all([R._send_sms_via_settings(n, texte) for n in numeros])
        return {"etat": ("envoyé à %d numéro(s)" if tous else "envoi incomplet (%d numéro(s))") % len(numeros), "numeros": len(numeros)}
    except Exception:
        frappe.log_error(title="Ristourne — SMS non parti", message=frappe.get_traceback())
        return {"etat": "échec de l'envoi du SMS", "numeros": len(numeros)}


def adresse_email(client: str) -> str | None:
    brut = (frappe.db.get_value("Customer", client, "email_id") or "").replace(";", ",")
    for morceau in brut.split(","):
        bonne = frappe.utils.validate_email_address(morceau.strip()) if morceau.strip() else ""
        if bonne:
            return bonne.strip()
    return None


def envoyer_email(client: str, sujet: str, texte: str) -> dict:
    """Par la file d'envoi de Frappe, avec le lien « ne plus recevoir ». Ne lève jamais."""
    adresse = adresse_email(client)
    if not adresse:
        return {"etat": "pas d'e-mail sur la fiche", "adresse": None}
    if simulation():
        return {"etat": "simulé (dev) vers %s" % adresse, "adresse": adresse}
    try:
        frappe.sendmail(recipients=[adresse], subject=sujet, message=page_email(texte), reference_doctype="Customer",
                        reference_name=client, unsubscribe_message="Ne plus recevoir nos messages par e-mail")
        return {"etat": "envoyé à %s" % adresse, "adresse": adresse}
    except Exception:
        frappe.log_error(title="Ristourne — e-mail non parti", message=frappe.get_traceback())
        return {"etat": "échec de l'envoi à %s" % adresse, "adresse": adresse}


def sujet(quoi: str, annee: int | None = None) -> str:
    annee = annee or getdate(nowdate()).year
    return rendre(SUJETS[quoi], {"annee": annee, "annee_precedente": annee - 1})


def parti(envoi: dict | None) -> bool:
    return str((envoi or {}).get("etat") or "").startswith(("envoyé", "simulé"))
