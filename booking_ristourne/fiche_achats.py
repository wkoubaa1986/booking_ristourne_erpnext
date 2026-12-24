"""Historique annuel des documents validés du seul client connecté au portail."""
from __future__ import annotations

from datetime import date
import re

import frappe
from frappe.utils import cint, flt, getdate, now_datetime

from booking_ristourne.catalogue_client import _client_du_token

DOCUMENTS = {
    "commandes": {"doctype": "Sales Order", "date": "transaction_date", "libelle": "Commande"},
    "livraisons": {"doctype": "Delivery Note", "date": "posting_date", "libelle": "Bon de livraison"},
    "factures": {"doctype": "Sales Invoice", "date": "posting_date", "libelle": "Facture"},
}
STATUTS = {
    "commandes": {
        "On Hold": "En attente", "To Deliver and Bill": "À livrer",
        "To Bill": "Livrée", "To Deliver": "À livrer", "Completed": "Terminée", "Closed": "Clôturée",
    },
    "livraisons": {
        "To Bill": "Livré", "Partially Billed": "Livré", "Completed": "Livré",
        "Return": "Retour", "Return Issued": "Retour enregistré", "Closed": "Clôturé",
    },
    "factures": {
        "Submitted": "Validée", "Paid": "Réglée", "Partly Paid": "Partiellement réglée",
        "Unpaid": "À régler", "Overdue": "Échéance dépassée", "Return": "Avoir",
        "Credit Note Issued": "Avoir émis", "Unpaid and Discounted": "À régler",
        "Partly Paid and Discounted": "Partiellement réglée", "Overdue and Discounted": "Échéance dépassée",
    },
}


#: Mode d'une échéance payée par un avoir client (customization_app.avoir_client.MODE_AVOIR).
MODE_AVOIR = "Avoir client"
#: Les montants de ristourne et d'avoir sont en monnaie de la société.
DEVISE_SOCIETE = "TND"
#: En dessous, un reste d'arrondi (un « Ristourne used » à 1e-13), pas une ristourne : aucune pastille.
SEUIL_PASTILLE = 0.0005
MOIS = ("Janvier", "Février", "Mars", "Avril", "Mai", "Juin", "Juillet", "Août", "Septembre", "Octobre",
        "Novembre", "Décembre")


def _annees_disponibles(jour):
    jour = getdate(jour)
    return [jour.year, jour.year - 1] if jour <= date(jour.year, 6, 30) else [jour.year]


def _entier(value, libelle, minimum, maximum):
    if isinstance(value, bool) or not re.fullmatch(r"[0-9]{1,10}", str(value).strip()):
        frappe.throw(f"{libelle} doit être un nombre entier.")
    n = int(value)
    if not minimum <= n <= maximum:
        frappe.throw(f"{libelle} doit être compris entre {minimum} et {maximum}.")
    return n


def _filtre(config):
    # Les noms SQL viennent exclusivement de DOCUMENTS, jamais de l'argument public.
    return (
        f"FROM `tab{config['doctype']}` WHERE customer = %(client)s AND docstatus = 1 "
        f"AND `{config['date']}` >= %(debut)s AND `{config['date']}` < %(fin)s"
    )


def _resume(config, params):
    rows = frappe.db.sql(
        f"SELECT currency, COUNT(*) AS nombre, SUM(grand_total) AS montant_ttc {_filtre(config)} "
        "GROUP BY currency ORDER BY currency",
        params, as_dict=True,
    )
    return {
        "nombre": sum(cint(r["nombre"]) for r in rows),
        "totaux": [{"devise": r["currency"], "montant_ttc": flt(r["montant_ttc"], 3)} for r in rows],
    }


def _sommes(rows, cle):
    out = {}
    for r in rows:
        out[r[cle]] = out.get(r[cle], 0.0) + flt(r["montant"])
    return out


def _ristournes_des_commandes(params, commandes):
    """{commande: ristourne déduite} d'après le journal de consommation (« Ristourne used » validé)."""
    if not commandes:
        return {}
    rows = frappe.db.sql(
        "SELECT sales_order AS commande, applied_amount AS montant FROM `tabRistourne used` "
        "WHERE customer = %(client)s AND docstatus = 1 AND sales_order IN %(commandes)s",
        dict(params, commandes=tuple(commandes)), as_dict=True,
    )
    return _sommes(rows, "commande")


def _avoirs(doctype, params, noms):
    """{document: avoir utilisé} : les échéances payées par un avoir client (mode « Avoir client »)."""
    if not noms:
        return {}
    # `doctype` vient de DOCUMENTS (Sales Order / Sales Invoice), jamais de l'argument public.
    rows = frappe.db.sql(
        f"SELECT ps.parent AS document, ps.payment_amount AS montant FROM `tabPayment Schedule` ps "
        f"JOIN `tab{doctype}` d ON d.name = ps.parent "
        f"WHERE d.customer = %(client)s AND d.docstatus = 1 AND ps.parenttype = '{doctype}' "
        "AND ps.mode_of_payment = %(mode)s AND ps.parent IN %(noms)s",
        dict(params, mode=MODE_AVOIR, noms=tuple(noms)), as_dict=True,
    )
    return _sommes(rows, "document")


def _commandes_des_factures(params, factures):
    """({facture: [commandes]}, {facture: remise HT de la facture}) pour les factures de la page."""
    if not factures:
        return {}, {}
    p = dict(params, factures=tuple(factures))
    liens = frappe.db.sql(
        "SELECT DISTINCT sii.parent AS facture, sii.sales_order AS commande FROM `tabSales Invoice Item` sii "
        "JOIN `tabSales Invoice` si ON si.name = sii.parent "
        "WHERE si.customer = %(client)s AND si.docstatus = 1 AND sii.parent IN %(factures)s "
        "AND COALESCE(sii.sales_order, '') != ''",
        p, as_dict=True,
    )
    remises = frappe.db.sql(
        f"SELECT name, discount_amount {_filtre(DOCUMENTS['factures'])} AND name IN %(factures)s",
        p, as_dict=True,
    )
    commandes = {}
    for l in liens:
        commandes.setdefault(l["facture"], []).append(l["commande"])
    return commandes, {r["name"]: flt(r["discount_amount"]) for r in remises}


def pastilles_facture(commandes, ristournes, avoirs_commandes, avoir_propre, remise, montant_ttc):
    """PURE. La ristourne et l'avoir montrés sur une facture.

    - Ristourne : celle de ses commandes, plafonnée à la remise réellement portée par la facture
      (une facture faite sans la remise n'a pas appliqué la ristourne ; une commande facturée en
      plusieurs fois ne la montre pas en entier sur chacune).
    - Avoir : ses propres échéances « Avoir client », sinon celles de ses commandes (l'avoir est
      posé sur la commande), plafonné à son montant.
    """
    ristourne = sum(ristournes.get(c, 0.0) for c in commandes)
    ristourne = min(ristourne, max(flt(remise), 0.0))
    avoir = avoir_propre if avoir_propre > SEUIL_PASTILLE else sum(avoirs_commandes.get(c, 0.0) for c in commandes)
    avoir = min(avoir, max(flt(montant_ttc), 0.0))
    return ristourne, avoir


def _pastilles(type_document, params, rows):
    """{document: (ristourne, avoir)} pour les commandes et les factures de la page ; rien pour les BL
    ni pour les retours (un avoir-facture n'applique ni ristourne ni avoir)."""
    noms = [r["name"] for r in rows if not cint(r.get("is_return"))]
    if type_document == "commandes":
        ristournes = _ristournes_des_commandes(params, noms)
        avoirs = _avoirs("Sales Order", params, noms)
        return {n: (ristournes.get(n, 0.0), avoirs.get(n, 0.0)) for n in noms}
    if type_document == "factures":
        commandes, remises = _commandes_des_factures(params, noms)
        toutes = sorted({c for cs in commandes.values() for c in cs})
        ristournes = _ristournes_des_commandes(params, toutes)
        avoirs_commandes = _avoirs("Sales Order", params, toutes)
        avoirs_propres = _avoirs("Sales Invoice", params, noms)
        ttc = {r["name"]: flt(r["grand_total"]) for r in rows}
        return {n: pastilles_facture(commandes.get(n, []), ristournes, avoirs_commandes,
                                     avoirs_propres.get(n, 0.0), remises.get(n, 0.0), ttc.get(n))
                for n in noms}
    return {}


def livraison_de_commande(per_delivered, delivery_status, bons):
    """PURE. L'état de livraison d'une commande et ses BL (les retours compris, signés).

    `bons` : [{reference, date, retour, ttc, net, net_commande}] — la part d'un BL qui revient à la
    commande est son TTC au prorata du HT de ses lignes pour elle (un BL ne couvre en pratique
    qu'une commande : c'est alors tout son TTC).
    États : « livree », « partielle » (pourcentage), « non_livree » ; « sans_objet » pour une commande
    sans article à livrer, « cloturee » pour une commande clôturée sans rien de livré.
    """
    pct = flt(per_delivered)
    if delivery_status == "Not Applicable":
        etat = "sans_objet"
    elif delivery_status == "Fully Delivered" or pct >= 99.995:
        etat = "livree"
    elif pct > 0:
        etat = "partielle"
    elif delivery_status == "Closed":
        etat = "cloturee"
    else:
        etat = "non_livree"
    out = []
    for b in bons or []:
        net, ttc = flt(b.get("net")), flt(b.get("ttc"))
        part = ttc * flt(b.get("net_commande")) / net if abs(net) > SEUIL_PASTILLE else ttc
        out.append({"reference": b["reference"], "date": str(getdate(b["date"])),
                    "retour": bool(cint(b.get("retour"))), "montant_ttc": flt(part, 3)})
    return {"etat": etat, "pourcentage": flt(min(max(pct, 0.0), 100.0), 1), "bons": out,
            "montant_livre": flt(sum(b["montant_ttc"] for b in out), 3)}


def _livraisons_des_commandes(params, rows):
    """{commande: livraison_de_commande(...)} pour les commandes de la page : leur état, puis leurs BL
    validés quelle que soit leur année (un BL de janvier peut livrer une commande de décembre)."""
    noms = [r["name"] for r in rows]
    if not noms:
        return {}
    p = dict(params, commandes=tuple(noms))
    etats = frappe.db.sql(
        f"SELECT name, per_delivered, delivery_status {_filtre(DOCUMENTS['commandes'])} AND name IN %(commandes)s",
        p, as_dict=True,
    )
    bons = frappe.db.sql(
        "SELECT dni.against_sales_order AS commande, dn.name AS reference, dn.posting_date AS date, "
        "dn.is_return AS retour, dn.grand_total AS ttc, dn.net_total AS net, SUM(dni.net_amount) AS net_commande "
        "FROM `tabDelivery Note Item` dni JOIN `tabDelivery Note` dn ON dn.name = dni.parent "
        "WHERE dn.customer = %(client)s AND dn.docstatus = 1 AND dni.against_sales_order IN %(commandes)s "
        "GROUP BY dni.against_sales_order, dn.name, dn.posting_date, dn.is_return, dn.grand_total, dn.net_total "
        "ORDER BY dn.posting_date, dn.name",
        p, as_dict=True,
    )
    par_commande = {}
    for b in bons:
        par_commande.setdefault(b["commande"], []).append(b)
    return {e["name"]: livraison_de_commande(e["per_delivered"], e["delivery_status"], par_commande.get(e["name"]))
            for e in etats}


def achats_par_mois(rows, annee, aujourd_hui):
    """PURE. Les achats livrés HT de l'année, mois par mois : un BL de retour (négatif) se déduit de
    son mois ; seuls les BL qui ne sont pas des retours font le nombre de livraisons. Les mois à venir
    de l'année en cours sont marqués (`a_venir`), le mois entamé aussi (`en_cours`) : la moyenne se
    calcule sur les mois complets, pour qu'un mois à peine commencé ne la tire pas vers le bas."""
    aujourd_hui = getdate(aujourd_hui)
    mois = [{"mois": m, "libelle": MOIS[m - 1], "ht": 0.0, "livraisons": 0,
             "a_venir": annee > aujourd_hui.year or (annee == aujourd_hui.year and m > aujourd_hui.month),
             "en_cours": annee == aujourd_hui.year and m == aujourd_hui.month}
            for m in range(1, 13)]
    for r in rows:
        m = mois[getdate(r["jour"]).month - 1]
        m["ht"] += flt(r["ht"])
        if not cint(r.get("is_return")):
            m["livraisons"] += 1
    for m in mois:
        m["ht"] = flt(m["ht"], 3)
    complets = [m for m in mois if not m["a_venir"] and not m["en_cours"]]
    total = flt(sum(m["ht"] for m in mois), 3)
    return {"annee": annee, "devise": DEVISE_SOCIETE, "mois": mois, "total_ht": total,
            "moyenne_ht": flt(sum(m["ht"] for m in complets) / len(complets), 3) if complets else 0.0,
            "livraisons": sum(m["livraisons"] for m in mois)}


def _mensuel(params, annee, aujourd_hui):
    config = DOCUMENTS["livraisons"]
    rows = frappe.db.sql(
        f"SELECT `{config['date']}` AS jour, base_net_total AS ht, is_return {_filtre(config)}",
        params, as_dict=True,
    )
    return achats_par_mois(rows, annee, aujourd_hui)


def _document(row, type_document, pastilles=None, livraisons=None):
    retour = bool(cint(row.get("is_return")))
    libelle = DOCUMENTS[type_document]["libelle"]
    if retour:
        libelle = "Avoir" if type_document == "factures" else "Retour de livraison"
    statut = libelle if retour else STATUTS[type_document].get(
        row.get("status"), "Validé" if type_document == "livraisons" else "Validée"
    )
    ristourne, avoir = (pastilles or {}).get(row["name"], (0.0, 0.0))
    # Liste explicite : ni compte lié, nom client, remarque, auteur, URL Desk ou
    # référence interne de rapprochement n'est publiée dans l'historique.
    return {
        # Ristourne déduite / avoir utilisé (monnaie de la société) : 0 quand il n'y en a pas.
        "ristourne": flt(ristourne, 3) if ristourne > SEUIL_PASTILLE else 0.0,
        "avoir": flt(avoir, 3) if avoir > SEUIL_PASTILLE else 0.0,
        # Le montant affiché est déjà net de la ristourne : on montre aussi ce qu'il aurait été sans elle.
        "avant_ristourne": flt(flt(row["grand_total"]) + ristourne, 3) if ristourne > SEUIL_PASTILLE else None,
        # Commandes seulement : livrée ou non, et ses BL avec leur montant (None pour les autres types).
        "livraison": (livraisons or {}).get(row["name"]) if type_document == "commandes" else None,
        "reference": row["name"],
        "date": str(getdate(row["jour"])),
        "libelle": libelle,
        "montant_ttc": flt(row["grand_total"], 3),
        "devise": row["currency"],
        "statut": statut,
        "retour": retour,
    }


@frappe.whitelist(allow_guest=True, methods=["POST"])
def historique(token=None, annee=None, type_document="commandes", page=1, taille=20):
    """Documents annuels validés ; montants séparés par type et par devise.

    L'année précédente est consultable jusqu'au 30 juin inclus. Une année fournie
    mais interdite est refusée : elle n'est jamais remplacée silencieusement.
    Les retours/avoirs validés restent visibles avec leur montant TTC signé natif.
    """
    client = _client_du_token(token)
    instant = now_datetime()
    annees = _annees_disponibles(instant.date())
    annee = annees[0] if annee is None else _entier(annee, "L'année", 1, 9998)
    if annee not in annees:
        frappe.throw("Cette année n'est pas accessible dans votre historique. Choisissez l'année courante.")
    if not isinstance(type_document, str) or type_document not in DOCUMENTS:
        frappe.throw("Choisissez commandes, livraisons ou factures.")
    page = _entier(page, "La page", 1, 10000)
    taille = _entier(taille, "La taille de page", 1, 50)
    params = {"client": client, "debut": date(annee, 1, 1), "fin": date(annee + 1, 1, 1)}
    # Ne pas additionner ces trois totaux : une même vente peut exister dans les
    # trois types. Les montants sont le grand_total TTC, pas la base HT de ristourne.
    resumes = {cle: _resume(config, params) for cle, config in DOCUMENTS.items()}
    config = DOCUMENTS[type_document]
    retour = "0 AS is_return" if type_document == "commandes" else "is_return"
    rows = frappe.db.sql(
        f"SELECT name, `{config['date']}` AS jour, grand_total, currency, status, {retour} "
        f"{_filtre(config)} ORDER BY `{config['date']}` DESC, name DESC LIMIT %(taille)s OFFSET %(offset)s",
        dict(params, taille=taille, offset=(page - 1) * taille), as_dict=True,
    )
    total = resumes[type_document]["nombre"]
    pages = (total + taille - 1) // taille
    pastilles = _pastilles(type_document, params, rows)
    livraisons = _livraisons_des_commandes(params, rows) if type_document == "commandes" else {}
    return {
        "mis_a_jour": str(instant),
        "annee": annee,
        "annees_disponibles": annees,
        "type_document": type_document,
        "documents": [_document(row, type_document, pastilles, livraisons) for row in rows],
        # Le graphique « Mes achats mensuels » : BL validés de l'année, HT, retours déduits.
        "mensuel": _mensuel(params, annee, instant.date()),
        "pagination": {
            "page": page, "taille": taille, "total": total, "pages": pages,
            "precedente": page > 1, "suivante": page < pages,
        },
        "resumes": resumes,
    }
