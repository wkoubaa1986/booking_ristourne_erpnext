"""Situation de paiement publique, limitée au client authentifié par son jeton.

Cette projection ne crée ni règlement, ni plafond, ni journal de consultation.
Les montants et les verdicts proviennent des calculs de gestion existants ; les
identifiants de paiement et les explications internes ne quittent pas le serveur.
"""
from __future__ import annotations

import frappe
from frappe.utils import add_days, add_months, cint, flt, getdate, now_datetime

from booking_ristourne import catalogue_client, ristourne
from customization_app import api, plafonds_b2b, politique_paiement

ANNONCE_SUSPENSION = (
    "Votre ristourne reste disponible et sera de nouveau utilisable dès régularisation."
)
ERREUR_LECTURE = "La situation de paiement est momentanément indisponible. Veuillez réessayer."

# Historique des paiements (23/12/2026) : les douze derniers mois, jamais avant 2026 (les écarts d'avant ne se
# remontent pas au client), et un nombre de lignes borné.
HISTORIQUE_DEBUT = "2026-01-01"
HISTORIQUE_MOIS = 12
HISTORIQUE_MAX = 300
# Lignes d'échéancier ou de gestion qui ne sont pas un règlement du client.
MODES_MASQUES = ("Dette non payée", "Perte de paiement")
MODE_RETENUE = "Retenue a la source vente"
LIBELLES_ETAT = {
    "banque": "Reçu à la banque",
    "encaisse": "Encaissé à la banque",
    "depose": "Déposé à la banque",
    "depose_echeance": "Déposé à la banque, à échéance",
    "chez_nous": "Chez nous, pas encore déposé à la banque",
    "recu": "Reçu",
    "carte": "Reçu par carte",
    "retenue": "Retenue prise en compte",
    "avoir": "Avoir pris en compte",
    "impaye": "Retourné impayé par la banque",
    "enregistre": "Enregistré",
}
# Ce que le client doit distinguer d'un coup d'œil : à la banque, encore chez nous, le reste.
FAMILLES = {"banque": "banque", "encaisse": "banque", "depose": "banque", "depose_echeance": "banque",
            "chez_nous": "chez_nous", "impaye": "impaye"}


def _indisponible():
    frappe.throw(ERREUR_LECTURE)


def _date(value):
    return str(getdate(value)) if value else None


def _ventilation_client(client):
    # La recherche peut aussi trouver d'autres noms ou téléphones : seule l'égalité
    # de l'identifiant issu du jeton autorise l'utilisation d'une ligne.
    lignes = api.get_relance_clients(search=client)["clients"]
    ligne = next((c for c in lignes if c.get("customer") == client), None)
    if ligne is None:
        return {"total": 0.0, "livree": 0.0, "non_livree": 0.0,
                "a_rapprocher": 0.0, "livraisons": []}
    ventilation = ligne.get("dette_livree")
    if not ventilation or not all(k in ventilation for k in (
        "total", "livree", "non_livree", "a_rapprocher", "livraisons"
    )):
        _indisponible()
    return ventilation


def _profil_public(regle):
    regle = regle or {}
    return {"profil": regle.get("profil"), "libelle_profil": regle.get("libelle_profil"),
            "type_profil": regle.get("type_profil") or "simple",
            "depart_delai": regle.get("depart_delai") or "livraison",
            "delais_tranches": list(regle.get("delais_tranches") or [])}


def _conditions(regle):
    if not regle:
        return None
    tiers = regle.get("type_profil") == "tiers"
    return {
        "jours_sans_papier": None if tiers else cint(regle["jours_dette"]),
        "jours_banque": None if tiers else cint(regle.get("jours_echeance")) or cint(regle["jours_dette"]),
        "accord_personnalise": bool(regle.get("accord")),
        "valable_jusqu_au": _date(regle.get("valable_jusqu_au")),
        "depart": regle.get("depart_delai") or "livraison",
        "especes": "reception", **_profil_public(regle),
    }


def _echeances_publiques(verdict):
    # Une liste blanche : aucune pièce, convention interne ou donnée d'un autre client.
    return [{"numero": cint(l.get("numero")), "limite": _date(l.get("limite")),
             "montant_initial": flt(l["montant_initial"], 3) if l.get("montant_initial") is not None else None,
             "montant_restant": flt(l["montant_restant"], 3) if l.get("montant_restant") is not None else None,
             "etat": l.get("etat"), "retard": cint(l.get("retard"))}
            for l in verdict.get("echeances") or []]


def _regrouper_bl(lignes):
    """Un BL peut provenir de plusieurs commandes ; son solde ne s'affiche qu'une fois."""
    groupes = {}
    rang = {"hors": 5, "a_rapprocher": 4, "a_verifier": 4, "delai": 3, "sous_seuil": 2, "sans_regle": 1, "couverte": 0}
    for ligne in lignes:
        cle = (ligne["bl"], ligne["livree_le"])
        if cle not in groupes:
            groupes[cle] = dict(ligne, commandes=[ligne["commande"]] if ligne["commande"] else [])
            continue
        current = groupes[cle]
        if any(current[k] != ligne[k] for k in ("profil", "type_profil", "depart_delai", "limite_sans_papier", "limite_banque")):
            _indisponible()
        current["montant"] = flt(current["montant"] + ligne["montant"], 3)
        if ligne["commande"] and ligne["commande"] not in current["commandes"]:
            current["commandes"].append(ligne["commande"])
        current["retard"] = max(current["retard"], ligne["retard"])
        current["etat"] = max((current["etat"], ligne["etat"]), key=lambda x: rang.get(x, 4))
        if current["type_profil"] == "tiers":
            current["echeances_fiables"] = current["echeances_fiables"] and ligne["echeances_fiables"]
            if len(current["echeances"]) != len(ligne["echeances"]):
                _indisponible()
            for a, b in zip(current["echeances"], ligne["echeances"]):
                if (a["numero"], a["limite"]) != (b["numero"], b["limite"]):
                    _indisponible()
                for key in ("montant_initial", "montant_restant"):
                    a[key] = flt(a[key] + b[key], 3) if a[key] is not None and b[key] is not None else None
                a["etat"] = max((a["etat"], b["etat"]), key=lambda x: rang.get(x, 4))
                a["retard"] = max(a["retard"], b["retard"])
    for ligne in groupes.values():
        ligne["commandes"].sort()
        ligne["commande"] = ligne["commandes"][0] if len(ligne["commandes"]) == 1 else None
        if ligne["type_profil"] == "tiers":
            if not ligne["echeances_fiables"]:
                from customization_app.echeances_paiement import A_VERIFIER
                ligne["motif_echeances"] = A_VERIFIER
                for echeance in ligne["echeances"]:
                    echeance.update(montant_restant=None, etat="a_rapprocher", retard=0)
            elif abs(flt(sum(e["montant_restant"] for e in ligne["echeances"]), 3) - ligne["montant"]) > .001:
                _indisponible()
    return sorted(groupes.values(), key=lambda l: (l["livree_le"] or "", l["bl"] or ""))


def _livraisons(client, groupe, ventilation, regles):
    lots = ventilation["livraisons"]
    bls = {l.get("bl") for l in lots if l.get("bl")}
    commandes = {l.get("commande") for l in lots if l.get("commande")}
    permis = set(frappe.get_all(
        "Delivery Note", filters={"name": ["in", sorted(bls)], "customer": client, "docstatus": 1},
        pluck="name", limit_page_length=0,
    )) if bls else set()
    commandes_permises = set(frappe.get_all(
        "Sales Order", filters={"name": ["in", sorted(commandes)], "customer": client},
        pluck="name", limit_page_length=0,
    )) if commandes else set()
    if permis != bls or commandes_permises != commandes:
        _indisponible()
    resultat = []
    for lot in lots:
        jour = _date(lot.get("jour"))
        # L'accord expire selon le BL réel, avant tout report à la fin de son mois.
        regle = politique_paiement.regle_du_client(regles, client, groupe, jour) if jour else None
        verdict = lot.get("situation") or {}
        tiers = bool(regle and regle.get("type_profil") == "tiers")
        if tiers and not verdict.get("echeances"):
            from customization_app.echeances_paiement import projeter_tiers
            verdict = projeter_tiers(regle, jour, None, lot["montant"], aujourdhui=getdate(now_datetime()))
        limite, banque = verdict.get("limite"), verdict.get("limite_banque")
        if tiers:
            limite = banque = None
        elif regle and jour:
            limite = limite or add_days(jour, cint(regle["jours_dette"]))
            banque = banque or add_days(jour, cint(regle.get("jours_echeance")) or cint(regle["jours_dette"]))
        resultat.append({
            "bl": lot.get("bl"), "commande": lot.get("commande"), "livree_le": jour,
            "montant": flt(lot["montant"], 3),
            "limite_sans_papier": _date(limite) if jour else None,
            "limite_banque": _date(banque) if jour else None,
            "etat": verdict.get("etat") or ("a_verifier" if not jour else "sous_seuil" if regle else "sans_regle"),
            "retard": cint(verdict.get("retard")), **_profil_public(regle),
            "date_base_echeances": _date(verdict.get("date_base_echeances")) if tiers else None,
            "echeances": _echeances_publiques(verdict) if tiers else [],
            "echeances_fiables": bool(verdict.get("echeances_fiables")) if tiers else None,
            "motif_echeances": verdict.get("motif_echeances") or "" if tiers else "",
        })
    return _regrouper_bl(resultat)


def _plafond(etat, ventilation):
    if etat is None:
        return None
    correspondances = (("dette_livree", "livree"), ("dette_non_livree", "non_livree"),
                       ("a_rapprocher", "a_rapprocher"), ("solde_comptable", "total"))
    if any(abs(flt(etat[a], 3) - flt(ventilation[b], 3)) > .001 for a, b in correspondances):
        # Ne jamais afficher un résumé et des livraisons issus de soldes divergents.
        _indisponible()
    return {
        "montant": flt(etat["plafond_effectif"], 3),
        "dette_livree": flt(etat["dette_livree"], 3),
        "disponible": flt(etat["marge"], 3),
        "taux_utilisation": etat["taux_utilisation"],
        "etat": etat["etat"],
        "atteint": bool(etat["atteint"]),
        "depasse": bool(etat["depasse"]),
    }


@frappe.whitelist(allow_guest=True, methods=["POST"])
def situation(token=None):
    """Lecture sans mutation ; aucun identifiant client n'est accepté en argument."""
    client = catalogue_client._client_du_token(token)
    instant = now_datetime()
    jour = getdate(instant)
    fiche = frappe.db.get_value("Customer", client, ["name", "customer_name", "customer_group"], as_dict=True)
    if not fiche:
        frappe.throw("Accès à la fiche client désactivé.", frappe.PermissionError)
    groupe = fiche.customer_group
    # Les lectures restent dans la transaction de la requête ; les caches sont
    # locaux à cette requête et le plafond est relu à chaque appel du portail.
    etat = plafonds_b2b.etat_client(client, aujourdhui=jour, actualiser=True)
    if groupe in plafonds_b2b.PALIERS and etat is None:
        _indisponible()
    ventilation = _ventilation_client(client)
    plafond = _plafond(etat, ventilation)
    regles = politique_paiement.regles()
    regle = politique_paiement.regle_du_client(regles, client, groupe, jour)
    livraisons = _livraisons(client, groupe, ventilation, regles)
    if abs(flt(sum(l["montant"] for l in livraisons), 3) - flt(ventilation["livree"], 3)) > .001:
        _indisponible()
    cagnotte = ristourne.get_customer_ristourne_status(client)
    if not cagnotte.get("ok"):
        _indisponible()
    suspendue = bool(etat and etat["ristourne_suspendue"])
    return {
        "mis_a_jour": str(instant),
        "devise": "TND",
        "client": {"nom": fiche.customer_name or fiche.name},
        "groupe": groupe,
        "plafond": plafond,
        "conditions": _conditions(regle),
        "dette": {
            "livree": flt(ventilation["livree"], 3),
            "non_livree": flt(ventilation["non_livree"], 3),
            "en_verification": flt(ventilation["a_rapprocher"], 3),
            "total": flt(ventilation["total"], 3),
        },
        "livraisons": livraisons,
        "ristourne": {
            "active": bool(cagnotte["has_active"]),
            "annee": cint(cagnotte["year"]),
            "montant_annuel": flt(cagnotte["annual_amount"], 3),
            "disponible": flt(cagnotte["available_to_date"], 3),
            "utilisee": flt(cagnotte["used_total"], 3),
            "utilisation_suspendue": suspendue,
            "annonce": ANNONCE_SUSPENSION if suspendue else "",
        },
    }


# ------------------------------------------------------------------ historique des paiements


def etat_du_paiement(mode, compte, *, banques, jour, date_piece, echeance=None, encaisse_le=None,
                     attente_cartes=None):
    """Où en est un règlement reçu du client : à la banque, encore chez nous, reçu en espèces… PURE.

    -> (code, date utile ou None), ou None quand la ligne n'est pas un règlement à montrer (dette posée en
    attente, perte décidée en interne, contre-remboursement non encore reversé). Le compte de dépôt de la pièce
    fait foi : un chèque ou une traite reste sur son portefeuille tant qu'il n'est pas déposé.
    """
    mode = (mode or "").strip()
    compte = compte or ""
    if "sans provision" in compte.lower():
        return "impaye", None
    if mode in MODES_MASQUES or compte in politique_paiement.COMPTES_DETTE:
        return None
    if mode == MODE_RETENUE:
        return "retenue", None
    if mode == "Avoir client":
        return "avoir", None
    date_piece = getdate(date_piece)
    echeance = getdate(echeance) if echeance else None
    if politique_paiement.est_papier(mode):
        if compte in politique_paiement.PORTEFEUILLES:
            return "chez_nous", echeance if echeance and echeance > date_piece else None
        if compte in banques:
            if encaisse_le:
                return "encaisse", getdate(encaisse_le)
            prevue = max(date_piece, echeance or date_piece)
            return ("depose", None) if prevue <= getdate(jour) else ("depose_echeance", prevue)
        return "recu", None
    if compte in banques:
        return "banque", None
    if (attente_cartes and compte == attente_cartes) or mode.lower().startswith("carte"):
        return "carte", None
    if mode == "Espèces":
        return "recu", None
    return "enregistre", None


def _mode_public(mode):
    mode = (mode or "").strip()
    if mode.lower().startswith("traite"):
        return "Traite"
    if mode.lower().startswith("carte"):
        return "Carte bancaire"
    if mode == MODE_RETENUE:
        return "Retenue à la source"
    if mode == "Avoir client":
        return "Avoir"
    return mode or "Règlement"


def _reference_publique(mode, reference):
    """Le numéro du chèque ou de la traite du client (et sa banque), jamais un libellé interne.

    Au dépôt, la référence reçoit « / BR:<bordereau> » ou « / RE:<référence de la banque> » : ces suites, comme
    un numéro de colis, restent chez nous.
    """
    if not politique_paiement.est_papier(mode):
        return None
    for morceau in (reference or "").split(" / "):
        morceau = morceau.strip()
        bas = morceau.lower()
        if not morceau or bas.startswith(("br:", "re:", "aramex")):
            continue
        for prefixe in ("traite n°", "chèque n°", "cheque n°"):
            if bas.startswith(prefixe):
                morceau = morceau[len(prefixe):].strip()
        if morceau and len(morceau) <= 40 and morceau[0].isdigit() and all(c.isalnum() or c in " -." for c in morceau):
            return morceau
        return None
    return None


def _attente_cartes():
    try:
        from bank_retenue_sync.bank import monetique
    except ImportError:
        return None
    return monetique.compte_attente()


def _documents_regles(client, pieces):
    """Commandes et factures DU CLIENT sur lesquelles chaque règlement est imputé."""
    if not pieces:
        return {}
    lignes = frappe.get_all(
        "Payment Entry Reference",
        filters={"parent": ["in", pieces], "parenttype": "Payment Entry",
                 "reference_doctype": ["in", ["Sales Order", "Sales Invoice"]]},
        fields=["parent", "reference_doctype", "reference_name"], order_by="idx asc", limit_page_length=0,
    )
    permis = set()
    for doctype in ("Sales Order", "Sales Invoice"):
        noms = sorted({l.reference_name for l in lignes if l.reference_doctype == doctype and l.reference_name})
        if noms:
            permis.update((doctype, n) for n in frappe.get_all(
                doctype, filters={"name": ["in", noms], "customer": client}, pluck="name", limit_page_length=0))
    resultat = {}
    for l in lignes:
        if (l.reference_doctype, l.reference_name) in permis:
            noms = resultat.setdefault(l.parent, [])
            if l.reference_name not in noms:
                noms.append(l.reference_name)
    return resultat


@frappe.whitelist(allow_guest=True, methods=["POST"])
def historique(token=None):
    """Les règlements reçus du client et où ils en sont. Lecture sans mutation ; le client vient du jeton seul."""
    from customization_app.credit_facture import comptes_bancaires_reglement

    client = catalogue_client._client_du_token(token)
    instant = now_datetime()
    jour = getdate(instant)
    if not frappe.db.get_value("Customer", client, "name"):
        frappe.throw("Accès à la fiche client désactivé.", frappe.PermissionError)
    debut = max(getdate(HISTORIQUE_DEBUT), getdate(add_months(jour, -HISTORIQUE_MOIS)))
    pieces = frappe.get_all(
        "Payment Entry",
        filters={"party_type": "Customer", "party": client, "docstatus": 1, "payment_type": "Receive",
                 "posting_date": ["between", [debut, jour]]},
        fields=["name", "posting_date", "mode_of_payment", "paid_to", "paid_amount", "reference_no",
                "reference_date", "clearance_date"],
        order_by="posting_date desc, creation desc", limit_page_length=HISTORIQUE_MAX + 1,
    )
    tronque = len(pieces) > HISTORIQUE_MAX
    pieces = pieces[:HISTORIQUE_MAX]
    banques = comptes_bancaires_reglement()
    attente = _attente_cartes()
    documents = _documents_regles(client, [p.name for p in pieces])
    paiements = []
    totaux = {"total": 0.0, "banque": 0.0, "chez_nous": 0.0, "nombre_chez_nous": 0}
    for p in pieces:
        etat = etat_du_paiement(p.mode_of_payment, p.paid_to, banques=banques, jour=jour, date_piece=p.posting_date,
                                echeance=p.reference_date, encaisse_le=p.clearance_date, attente_cartes=attente)
        if etat is None:
            continue
        code, date_etat = etat
        montant = flt(p.paid_amount, 3)
        famille = FAMILLES.get(code, "autre")
        papier = politique_paiement.est_papier(p.mode_of_payment)
        echeance = getdate(p.reference_date) if papier and p.reference_date else None
        # Une liste blanche : ni le nom de la pièce, ni le compte, ni une remarque interne ne sortent.
        paiements.append({
            "date": _date(p.posting_date), "mode": _mode_public(p.mode_of_payment), "montant": montant,
            "reference": _reference_publique(p.mode_of_payment, p.reference_no),
            "echeance": _date(echeance) if echeance and echeance > getdate(p.posting_date) else None,
            "etat": code, "libelle_etat": LIBELLES_ETAT[code], "date_etat": _date(date_etat), "famille": famille,
            "documents": documents.get(p.name, []),
        })
        if code != "impaye":
            totaux["total"] = flt(totaux["total"] + montant, 3)
        if famille in ("banque", "chez_nous"):
            totaux[famille] = flt(totaux[famille] + montant, 3)
        if famille == "chez_nous":
            totaux["nombre_chez_nous"] += 1
    return {"mis_a_jour": str(instant), "devise": "TND", "depuis": str(debut), "tronque": tronque,
            "paiements": paiements, "totaux": totaux}
