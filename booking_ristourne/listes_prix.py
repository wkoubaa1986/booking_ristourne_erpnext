# -*- coding: utf-8 -*-
"""Qui peut ouvrir une « Liste prix documents » sans être connecté à ERPNext (06/12/2026).

Avant : le rôle Invité avait le droit de lire et d'imprimer TOUTES les listes de prix. Leurs noms se devinent
(« Liste Prix - <famille> - Compte Pro ») : n'importe qui lisait les prix des professionnels.

Maintenant, trois façons d'ouvrir une liste, et pas une de plus :
  1. le client, depuis sa fiche (/fiche_client), avec le JETON de sa fiche : les listes de SA liste de prix, les
     listes publiques (« Vente standard ») et celles faites pour lui ;
  2. n'importe qui avec un LIEN À CLÉ que l'équipe a envoyé (page en ligne ou PDF) : la clé est une signature du
     nom de la liste et d'une date de fin, calculée avec le secret du site. Rien n'est stocké ; les listes
     refaites chaque nuit gardent leur nom, donc le lien montre toujours les prix du jour ;
  3. un employé connecté qui a le droit de lire la liste.

Sa demande : « je veux que le client puisse la voir de sa fiche client et aussi pouvoir l'envoyer par lien ou PDF ».
"""
from __future__ import annotations

import hashlib
import hmac
from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.utils import add_days, cint, formatdate, getdate, nowdate

DOCTYPE = "Liste prix documents"
PUBLIQUE = "Vente standard"
FORMATS = ("Liste des prix", "Liste prix client")
JOURS_DU_LIEN = 90            # durée d'un lien envoyé (mon choix, à régler si besoin)
METHODE = "/api/method/booking_ristourne.listes_prix.ouvrir"
LIEN_PERIME = "Ce lien n’est plus valable. Demandez un nouveau lien à Aqua World."


# ---------------------------------------------------------------------------
# La clé d'un lien envoyé
# ---------------------------------------------------------------------------

def _secret() -> bytes:
    from frappe.utils.password import get_encryption_key

    return str(get_encryption_key() or "").encode("utf-8")


def _signature(name: str, expire: str) -> str:
    return hmac.new(_secret(), f"liste-prix|{name}|{expire}".encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def cle_valide(name, expire, recue, aujourdhui=None) -> bool:
    """La clé reçue est-elle celle de CETTE liste, pour une date de fin pas encore passée ?"""
    if not (name and expire and recue):
        return False
    try:
        fin = getdate(str(expire))
    except Exception:
        return False
    if not fin or fin < getdate(aujourdhui or nowdate()):
        return False
    return hmac.compare_digest(_signature(str(name), str(fin)), str(recue))


def _format(format_impression) -> str | None:
    return format_impression if format_impression in FORMATS else None


def lien_a_envoyer(name: str, pdf: bool = False, format_impression: str | None = None, entete: bool = True,
                   jours: int = JOURS_DU_LIEN, aujourdhui=None) -> str:
    """Adresse complète, à coller dans un message : elle s'ouvre sans connexion jusqu'à sa date de fin."""
    expire = str(add_days(getdate(aujourdhui or nowdate()), max(1, cint(jours))))
    parametres = {"name": name, "exp": expire, "cle": _signature(name, expire)}
    if pdf:
        parametres["pdf"] = 1
    if _format(format_impression):
        parametres["format"] = format_impression
    if not entete:
        parametres["entete"] = 0
    return frappe.utils.get_url(METHODE + "?" + urlencode(parametres))


def lien_fiche(token: str, name: str) -> str:
    """Adresse d'une liste pour le client connecté à sa fiche (elle vit le temps de son jeton)."""
    return METHODE + "?" + urlencode({"token": token, "name": name})


# ---------------------------------------------------------------------------
# Ce qu'un client voit depuis sa fiche
# ---------------------------------------------------------------------------

def visible_par_le_client(customer: str, name: str) -> bool:
    """Sa liste de prix, les listes publiques, et les listes faites pour lui. Jamais celles d'un autre."""
    liste = frappe.db.get_value(DOCTYPE, name, ["custom_client", "liste_des_prix", "docstatus"], as_dict=True)
    if not liste or cint(liste.docstatus) != 1:
        return False
    if liste.custom_client:
        return liste.custom_client == customer
    from booking_ristourne.catalogue_client import liste_de_prix_du_client

    return liste.liste_des_prix in (liste_de_prix_du_client(customer), PUBLIQUE)


# ---------------------------------------------------------------------------
# L'ouverture
# ---------------------------------------------------------------------------

def imprimer(name: str, format_impression: str | None = None, pdf: bool = False, sans_entete: int = 0):
    """La liste en page ou en PDF, POUR QUELQU'UN DONT LE DROIT VIENT D'ÊTRE VÉRIFIÉ (jeton, clé ou employé).
    L'impression de Frappe redemande sinon le droit de lecture, que le rôle Invité n'a plus."""
    ancien = frappe.flags.ignore_print_permissions
    frappe.flags.ignore_print_permissions = True
    try:
        return frappe.get_print(DOCTYPE, name, print_format=format_impression, as_pdf=bool(pdf), no_letterhead=sans_entete)
    finally:
        frappe.flags.ignore_print_permissions = ancien


@frappe.whitelist(allow_guest=True)
def ouvrir(token=None, name=None, exp=None, cle=None, pdf=0, format=None, entete=1):
    """La liste en page (comme avant) ou en PDF. Voir en tête du fichier qui a le droit."""
    name = (name or "").strip()
    client = None
    if token:
        from booking_ristourne.catalogue_client import _client_du_token

        client = _client_du_token(token)
        if not name or not visible_par_le_client(client, name):
            frappe.throw(_("Liste introuvable."), frappe.DoesNotExistError)
    elif cle:
        if not cle_valide(name, exp, cle) or not frappe.db.exists(DOCTYPE, name):
            frappe.throw(_(LIEN_PERIME), frappe.PermissionError)
    elif frappe.session.user == "Guest" or not name or not frappe.has_permission(DOCTYPE, "read", name):
        frappe.throw(_("Liste introuvable."), frappe.PermissionError)

    format_impression = _format(format)
    if format_impression and not frappe.db.exists("Print Format", format_impression):
        format_impression = None
    sans_entete = 0 if cint(entete) else 1

    if client:
        from booking_ristourne import journal

        journal.tracer(client, journal.PDF, name)
        frappe.db.commit()

    if cint(pdf):
        frappe.local.response.filename = "{0}.pdf".format(name.replace(" ", "-").replace("/", "-"))
        frappe.local.response.filecontent = imprimer(name, format_impression, pdf=True, sans_entete=sans_entete)
        frappe.local.response.type = "pdf"
        return None

    from werkzeug.wrappers import Response

    page = imprimer(name, format_impression, sans_entete=sans_entete)
    reponse = Response(page, mimetype="text/html")
    reponse.headers["Cache-Control"] = "no-store"                  # des prix : jamais gardés par un relais
    reponse.headers["X-Robots-Tag"] = "noindex, nofollow"
    return reponse


LIBELLES = {"Liste des prix": "📘 Catalogue (avec descriptions)", "Liste prix client": "📄 Simple (prix, remise, quantités)"}


@frappe.whitelist()
def liens(name: str) -> dict:
    """Pour l'équipe : les liens à envoyer à un client (page en ligne et PDF, dans les deux présentations) et leur
    date de fin. Sans en-tête de lettre : les deux formats portent déjà le leur."""
    frappe.has_permission(DOCTYPE, "read", name, throw=True)
    expire = add_days(getdate(nowdate()), JOURS_DU_LIEN)
    formats = [f for f in FORMATS if frappe.db.exists("Print Format", f)]
    return {"name": name, "expire": str(expire), "expire_le": formatdate(expire, "dd/MM/yyyy"), "jours": JOURS_DU_LIEN,
            "formats": [{"format": f, "libelle": LIBELLES[f],
                         "page": lien_a_envoyer(name, format_impression=f, entete=False),
                         "pdf": lien_a_envoyer(name, pdf=True, format_impression=f, entete=False)} for f in formats]}


@frappe.whitelist()
def tarifs_equipe(codes, liste):
    """Source commune du formulaire et de « gener liste prix », y compris depuis le job de nuit."""
    import json
    from booking_ristourne import catalogue_client as C

    frappe.has_permission(DOCTYPE, "create", throw=True)
    if isinstance(codes, str):
        codes = json.loads(codes)
    if not isinstance(codes, list) or not all(isinstance(c, str) for c in codes):
        frappe.throw(_("Liste d’articles invalide."))
    if not liste or not isinstance(liste, str) or not frappe.db.get_value(
            "Price List", {"name": liste, "selling": 1, "enabled": 1}):
        frappe.throw(_("Choisissez une liste de prix de vente active."))
    items = frappe.get_all("Item", filters={"item_code": ["in", codes], "disabled": 0, "is_sales_item": 1,
                                             "has_variants": 0}, fields=C.CHAMPS_ITEM) if codes else []
    fiches = C._fiches_prix(items, liste)
    modeles = {it.item_code: it.variant_of for it in items}
    descriptions = {it.item_code: frappe.utils.strip_html(it.description or "").strip() for it in items}
    lignes = []
    for c in codes:
        f = fiches.get(c)
        if f:
            lignes.append(dict(item_code=c, variant_of=modeles[c], item_group=f["item_group"], item_name=f["item_name"],
                               stock_uom=f["stock_uom"], description=descriptions[c], brand=f["brand"],
                               tax_rate=f["tva"], price_ht=f["prix_ht"], price=f["prix_ttc"],
                               base_price=f["prix_standard_ttc"], remise=f["remise_pct"],
                               prix_ttc_promo=C._prix_promo(f)))
    return [lignes, C.promotions(fiches.values())]
