# -*- coding: utf-8 -*-
"""Page « Ristournes » (/app/ristournes) — régler les barèmes et voir ce qui est gagné, donné, utilisé (06/12/2026).

Sa demande : « est-ce que tu peux me créer une UI pour paramétrer les ristournes, voir ce qui est utilisé et tout ».

Rappel du fonctionnement (booking_ristourne.ristourne / sales_order) :
  - un BARÈME (« Ristourne ») par groupe de clients — ou par client — et par année : des tranches d'achats HT, un
    taux par tranche. Le calcul est PAR TRANCHES, comme un impôt : chaque taux ne porte que sur sa tranche — ou,
    si le barème le dit (« Sur tout le montant »), le taux de la tranche atteinte porte sur tous les achats ;
  - ce que le client achète pendant l'année N (bons de livraison validés, HT) lui fait GAGNER une ristourne ;
  - le 1er janvier N+1, ce montant devient sa CAGNOTTE (« Ristourne Active ») : libérée par douzièmes, utilisée en
    remise sur ses commandes (« Ristourne used »), perdue au 31 décembre.

Cette page ne recalcule rien à sa façon : mêmes ventes et même calcul que `ristourne.py`.
Lecture : direction et responsables des ventes. Écriture (barèmes) : direction seulement.
"""
from __future__ import annotations

import json

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate

from booking_ristourne import comptes_lies
from booking_ristourne import messages_ristourne as M
from booking_ristourne import ristourne as R

BAREME = "Ristourne"
PALIER = "Palier ristourne"
ECRITURE = "System Manager"
LECTURE = ("System Manager", "Sales Manager")
SANS_LIMITE = 9_999_999          # au-delà, le « maximum » enregistré veut dire « et plus »
MAX_ENREGISTRE = "100000000000"  # ce qu'on écrit pour « et plus » (valeur déjà utilisée par ses barèmes)


# ---------------------------------------------------------------------------
# Les tranches (pur)
# ---------------------------------------------------------------------------

def lire_paliers(lignes) -> list[dict]:
    """Lignes « Palier ristourne » -> [{min, max (None = et plus), taux}], dans l'ordre des montants."""
    paliers = []
    for l in lignes or []:
        maximum = flt(l.get("montant_ht_maximum"))
        paliers.append({"min": flt(l.get("montant_ht_minimum")),
                        "max": None if (not maximum or maximum >= SANS_LIMITE) else maximum,
                        "taux": flt(l.get("pourcentage_de_réduction"))})
    return sorted(paliers, key=lambda p: p["min"])


def valider_paliers(paliers) -> list[dict]:
    """Des tranches qui se suivent sans trou, de 0 à « et plus ». Lève une erreur lisible sinon."""
    if isinstance(paliers, str):
        paliers = json.loads(paliers or "[]")
    propres = []
    for p in paliers or []:
        maximum = p.get("max")
        propres.append({"min": flt(p.get("min")), "max": None if maximum in (None, "") else flt(maximum),
                        "taux": flt(p.get("taux"))})
    if not propres:
        frappe.throw(_("Il faut au moins une tranche."))
    propres.sort(key=lambda p: p["min"])
    if propres[0]["min"] != 0:
        frappe.throw(_("La première tranche doit commencer à 0."))
    for i, p in enumerate(propres):
        dernier = i == len(propres) - 1
        if not 0 <= p["taux"] <= 100:
            frappe.throw(_("Tranche {0} : le taux doit être entre 0 et 100 %.").format(i + 1))
        if dernier:
            if p["max"] is not None and p["max"] < SANS_LIMITE:
                frappe.throw(_("La dernière tranche doit être « et plus » (sans maximum)."))
            p["max"] = None
            continue
        if p["max"] is None or p["max"] <= p["min"]:
            frappe.throw(_("Tranche {0} : le maximum doit dépasser le minimum.").format(i + 1))
        if propres[i + 1]["min"] != p["max"]:
            frappe.throw(_("Tranche {0} : la tranche suivante doit commencer à {1}, sans trou ni chevauchement.")
                         .format(i + 1, _montant(p["max"])))
    return propres


def _montant(v) -> str:
    v = flt(v)
    return str(int(v)) if v == int(v) else repr(v)


def _lignes(paliers) -> list[dict]:
    """[{min, max, taux}] -> lignes « Palier ristourne » comme le calcul les attend."""
    return [{"montant_ht_minimum": _montant(p["min"]),
             "montant_ht_maximum": MAX_ENREGISTRE if p["max"] is None else _montant(p["max"]),
             "pourcentage_de_réduction": p["taux"]} for p in paliers]


def mode_valide(mode) -> str:
    return R.MODE_TOUT if mode == R.MODE_TOUT else R.MODE_TRANCHES


def calcul(total_ht, paliers, mode=None) -> dict:
    """Ce qu'un montant d'achats HT rapporte avec ces tranches — le calcul même de `ristourne.py`, par tranches ou
    sur tout le montant selon le barème."""
    total = max(0.0, flt(total_ht))
    montant, _detail = R.calculate_cumulative_ristourne(total, _lignes(paliers), mode_valide(mode))
    tranche = next((p for p in paliers if total >= p["min"] and (p["max"] is None or total < p["max"])), None)
    suivante = None
    if tranche and tranche["max"] is not None:
        suivante = next((p for p in paliers if p["min"] == tranche["max"]), None)
    return {"ristourne": round(flt(montant), 3),
            "taux_effectif": round(flt(montant) / total * 100, 2) if total else 0.0,
            "taux_tranche": tranche["taux"] if tranche else 0.0,
            "manque": round(tranche["max"] - total, 3) if suivante else None,
            "taux_suivant": suivante["taux"] if suivante else None}


# ---------------------------------------------------------------------------
# Lecture
# ---------------------------------------------------------------------------

def _garde(ecrire: bool = False):
    frappe.only_for(ECRITURE if ecrire else LECTURE)


def _baremes(annee: int) -> list[dict]:
    """Les barèmes validés qui couvrent l'année."""
    debut, fin = f"{annee}-01-01", f"{annee}-12-31"
    docs = frappe.get_all(BAREME, filters={"docstatus": 1, "valable_de": ["<=", fin], "valable_jusquà": [">=", debut]},
                          fields=["name", "client", "group_client", "valable_de", "valable_jusquà", "modified", "mode_de_calcul"],
                          order_by="group_client, client")
    lignes = frappe.get_all(PALIER, filters={"parent": ["in", [d.name for d in docs] or [""]], "parenttype": BAREME},
                            fields=["parent", "montant_ht_minimum", "montant_ht_maximum", "pourcentage_de_réduction"],
                            order_by="idx", limit_page_length=0)
    par_doc = {}
    for l in lignes:
        par_doc.setdefault(l.parent, []).append(l)
    return [{"name": d.name, "client": d.client or None, "groupe": d.group_client or None,
             "de": str(d.valable_de), "a": str(d.get("valable_jusquà")), "modifie_le": str(d.modified)[:10],
             "mode": mode_valide(d.get("mode_de_calcul")),
             "paliers": lire_paliers(par_doc.get(d.name))} for d in docs]


def _annees() -> list[int]:
    lignes = frappe.db.sql(f"select min(year(valable_de)), max(year(`valable_jusquà`)) from `tab{BAREME}` where docstatus = 1")
    cette = getdate(nowdate()).year
    premiere = cint(lignes[0][0]) if lignes and lignes[0][0] else cette
    derniere = max(cint(lignes[0][1]) if lignes and lignes[0][1] else cette, cette + 1)
    return list(range(min(premiere, cette), derniere + 1))


def _mois_liberes(annee: int, aujourdhui) -> int:
    """Douzièmes de cagnotte libérés : le mois en cours compte (règle de sales_order._months_elapsed)."""
    jour = getdate(aujourdhui)
    if annee < jour.year:
        return 12
    if annee > jour.year:
        return 0
    return max(1, min(12, jour.month))


def _gains(annee: int, baremes: list[dict]) -> list[dict]:
    """Ce que chaque client a gagné sur l'année avec SON barème (le sien avant celui de son groupe).
    Comptes liés (comptes_lies.py) : une seule ligne, celle du compte principal, avec les achats de tous ses comptes."""
    par_client = {b["client"]: b for b in baremes if b["client"]}
    par_groupe = {b["groupe"]: b for b in baremes if b["groupe"] and not b["client"]}
    if not (par_client or par_groupe):
        return []
    lies = comptes_lies.carte()                        # {compte lié: compte principal}
    familles = comptes_lies.familles()                 # {compte principal: [comptes liés]}
    clients = frappe.get_all("Customer", filters={"disabled": 0}, or_filters=[
        ["customer_group", "in", list(par_groupe) or [""]], ["name", "in", list(par_client) or [""]]],
        fields=["name", "customer_name", "customer_group"], limit_page_length=0)
    clients = [c for c in clients if c.name not in lies]          # un compte lié est compté dans la ligne de son principal
    if not clients:
        return []
    achats, ttc = {}, {}
    for b in baremes:                                  # un barème = une période : les ventes de SA période
        concernes = [c.name for c in clients if (par_client.get(c.name) or par_groupe.get(c.customer_group)) is b]
        if not concernes:
            continue
        comptes = concernes + [l for c in concernes for l in familles.get(c, [])]
        for client, total, total_ttc in frappe.db.sql(
                """select customer, sum(base_net_total), sum(base_grand_total) from `tabDelivery Note`
                   where docstatus = 1 and posting_date between %s and %s and customer in %s group by customer""",
                (b["de"], b["a"], tuple(comptes))):
            chef = lies.get(client, client)
            achats[chef] = achats.get(chef, 0.0) + flt(total)
            ttc[chef] = ttc.get(chef, 0.0) + flt(total_ttc)   # la ristourne se calcule sur le HT ; le TTC sert à comparer
    noms_lies = _noms([l for c in clients for l in familles.get(c.name, [])])
    lignes = []
    for c in clients:
        total = achats.get(c.name)
        if not total:
            continue
        b = par_client.get(c.name) or par_groupe.get(c.customer_group)
        lignes.append(dict({"client": c.name, "nom": c.customer_name, "groupe": c.customer_group, "bareme": b["name"],
                            "propre": bool(par_client.get(c.name)), "achats": round(total, 3),
                            "comptes": [noms_lies.get(l) or l for l in familles.get(c.name, [])],
                            "achats_ttc": round(ttc.get(c.name) or 0, 3)}, **calcul(total, b["paliers"], b["mode"])))
    return sorted(lignes, key=lambda l: -l["achats"])


def _noms(clients) -> dict:
    clients = list(set(clients))
    if not clients:
        return {}
    return dict(frappe.get_all("Customer", filters={"name": ["in", clients]}, fields=["name", "customer_name"],
                               as_list=True, limit_page_length=0))


def _cagnottes(annee: int, aujourdhui) -> list[dict]:
    """Les cagnottes de l'année. Comptes liés : UNE ligne, la cagnotte commune (celles de tous les comptes, moins ce
    que chacun a pris) — comme sur la commande (sales_order._find_active_n1)."""
    debut, fin = f"{annee}-01-01", f"{annee}-12-31"
    actives = frappe.get_all("Ristourne Active", filters={"docstatus": 1, "valid_from": ["<=", fin], "valid_to": [">=", debut]},
                             fields=["name", "customer", "annual_amount", "valid_from", "valid_to"], limit_page_length=0)
    if not actives:
        return []
    lies = comptes_lies.carte()
    familles = comptes_lies.familles()
    chefs = {lies.get(a.customer, a.customer) for a in actives}
    comptes = {c for chef in chefs for c in [chef] + familles.get(chef, [])}
    noms = _noms(comptes)
    usages = frappe.get_all("Ristourne used", filters={"docstatus": 1, "customer": ["in", list(comptes)],
                                                       "posting_date": ["between", [debut, fin + " 23:59:59"]]},
                            fields=["customer", "sales_order", "posting_date", "applied_amount"],
                            order_by="posting_date desc", limit_page_length=0)
    par_chef = {}
    for u in usages:
        chef = lies.get(u.customer, u.customer)
        par_chef.setdefault(chef, []).append({"commande": u.sales_order, "date": str(u.posting_date)[:10],
                                              "montant": round(flt(u.applied_amount), 3),
                                              "compte": (noms.get(u.customer) or u.customer) if familles.get(chef) else None})
    annuels = {}
    for a in actives:
        chef = lies.get(a.customer, a.customer)
        annuels.setdefault(chef, {"annuel": 0.0, "active": a.name})
        annuels[chef]["annuel"] += flt(a.annual_amount)
    mois = _mois_liberes(annee, aujourdhui)
    lignes = []
    for chef, x in annuels.items():
        annuel = x["annuel"]
        utilise = round(sum(u["montant"] for u in par_chef.get(chef, [])), 3)
        libere = round(annuel / 12.0 * mois, 3)
        lignes.append({"client": chef, "nom": noms.get(chef) or chef, "active": x["active"],
                       "comptes": [noms.get(l) or l for l in familles.get(chef, [])],
                       "annuel": round(annuel, 3), "libere": libere, "utilise": utilise,
                       "disponible": round(max(0.0, libere - utilise), 3), "reste": round(max(0.0, annuel - utilise), 3),
                       "utilisations": par_chef.get(chef, [])})
    return sorted(lignes, key=lambda l: -l["annuel"])


def _familles() -> list[dict]:
    """Les comptes liés, pour le bloc de la page : un compte principal et ceux qui sont comptés avec lui."""
    familles = comptes_lies.familles()
    noms = _noms(list(familles) + [l for ls in familles.values() for l in ls])
    return sorted(({"principal": chef, "nom": noms.get(chef) or chef,
                    "comptes": [{"client": l, "nom": noms.get(l) or l} for l in ls]} for chef, ls in familles.items()),
                  key=lambda f: f["nom"])


def _palier_proche() -> dict | None:
    """Le troisième message, « palier presque atteint » : il appartient aux relances des pros de customization_app
    (réglé dans Clients B2B). La page le montre et y renvoie ; None si cette application n'est pas là."""
    try:
        from customization_app import modeles_sms, relances_pro

        cfg = relances_pro.reglages()
        return {"actif": bool(cint(cfg.get("actif")) and cint(cfg.get("palier_actif"))), "part": flt(cfg.get("palier_part")),
                "attente": relances_pro.pas_commence(cfg, nowdate()), "texte": modeles_sms.textes().get("pro_palier") or ""}
    except Exception:
        return None


def _exemple(gains: list[dict], annee: int) -> dict:
    """De quoi montrer chaque message avec de vrais chiffres : le premier gagnant de l'année, sinon un exemple."""
    g = next((x for x in gains if x["ristourne"] > 0), None)
    return {"client": g["client"] if g else None,
            "annuel": {"nom_client": g["nom"] if g else "STE EXEMPLE", "annee": annee + 1, "annee_precedente": annee,
                       "montant": R._format_tnd(g["ristourne"] if g else 1250), "lien_fiche": M.lien_fiche(),
                       "signature": M.signature()}}


def _valeurs_exemple(quoi: str, gains: list[dict], annee: int) -> dict:
    ex = _exemple(gains, annee)
    if quoi == M.ANNUEL:
        return ex["annuel"]
    if ex["client"]:
        return M.valeurs_situation(ex["client"])
    return {"nom_client": "STE EXEMPLE", "annee": annee, "annee_suivante": annee + 1, "achats": "42 500", "ristourne": "850,000",
            "taux": "2", "manque": "7 500", "taux_suivant": "3", "disponible": "120,000", "lien_fiche": M.lien_fiche(),
            "signature": M.signature()}


def _messages(gains: list[dict], annee: int) -> dict:
    """Le bloc « Messages aux clients » : ce qui part, quand, à qui, avec quel texte."""
    gagnants = [g for g in gains if g["ristourne"] > 0]
    choix = (M._valeur("rist_annuel_sms") or "").strip()
    textes = {}
    for quoi in (M.ANNUEL, M.SITUATION):
        modele = M.modele(quoi)
        rendu = M.rendre(modele, _valeurs_exemple(quoi, gains, annee))
        textes[quoi] = {"texte": modele, "defaut": M.DEFAUTS[quoi], "modifie": modele != M.DEFAUTS[quoi],
                        "balises": M.BALISES[quoi], "exemple": rendu, "analyse": M.analyser(rendu)}
    return {
        "simulation": M.simulation(),
        "annuel": dict(textes[M.ANNUEL], sms=M.annuel_sms_actif(), sms_regle=choix in ("Oui", "Non"),
                       email=M.annuel_email_actif(), annee_envoi=annee + 1, gagnants=len(gagnants),
                       montant=round(sum(g["ristourne"] for g in gagnants), 3),
                       avec_numero=sum(1 for g in gagnants if R._customer_phones(g["client"])),
                       avec_email=sum(1 for g in gagnants if M.adresse_email(g["client"]))),
        "situation": textes[M.SITUATION],
        "palier": _palier_proche(),
    }


@frappe.whitelist()
def etat(annee=None) -> dict:
    """Tout ce que la page affiche pour une année."""
    _garde()
    aujourdhui = getdate(nowdate())
    annee = cint(annee) or aujourdhui.year
    baremes = _baremes(annee)
    for b in baremes:
        if b["client"]:
            b["nom"] = frappe.db.get_value("Customer", b["client"], "customer_name") or b["client"]
            b["clients"] = 1
        else:
            b["nom"] = b["groupe"]
            b["clients"] = frappe.db.count("Customer", {"disabled": 0, "customer_group": b["groupe"]})
    gains = _gains(annee, baremes)
    for b in baremes:
        siens = [g for g in gains if g["bareme"] == b["name"]]
        b["acheteurs"] = len(siens)
        b["gagnants"] = sum(1 for g in siens if g["ristourne"] > 0)
        b["achats"] = round(sum(g["achats"] for g in siens), 3)
        b["accorde"] = round(sum(g["ristourne"] for g in siens), 3)          # le total que ce barème accorde sur l'année
    cagnottes = _cagnottes(annee, aujourdhui)
    avec_bareme = {b["groupe"] for b in baremes if b["groupe"] and not b["client"]}
    sans = [g.name for g in frappe.get_all("Customer Group", filters={"is_group": 0}, fields=["name", "default_price_list"])
            if g.name not in avec_bareme and g.default_price_list and g.default_price_list != "Vente standard"]
    suivants = _baremes(annee + 1)
    return {
        "annee": annee, "annees": _annees(), "cette_annee": aujourdhui.year, "peut_regler": ECRITURE in frappe.get_roles(),
        "mois_liberes": _mois_liberes(annee, aujourdhui),
        "baremes": baremes, "groupes_sans_bareme": sorted(sans),
        "a_reconduire": [b["nom"] for b in baremes if not any(
            (s["client"], s["groupe"]) == (b["client"], b["groupe"]) for s in suivants)],
        "gains": gains, "cagnottes": cagnottes, "familles": _familles(), "messages": _messages(gains, annee),
        "totaux": {"achats": round(sum(g["achats"] for g in gains), 3),
                   "achats_ttc": round(sum(g["achats_ttc"] for g in gains), 3), "gagne": round(sum(g["ristourne"] for g in gains), 3),
                   "gagnants": sum(1 for g in gains if g["ristourne"] > 0), "acheteurs": len(gains),
                   "cagnottes": round(sum(c["annuel"] for c in cagnottes), 3),
                   "utilise": round(sum(c["utilise"] for c in cagnottes), 3),
                   "disponible": round(sum(c["disponible"] for c in cagnottes), 3),
                   "reste": round(sum(c["reste"] for c in cagnottes), 3)},
    }


# ---------------------------------------------------------------------------
# Écriture (direction)
# ---------------------------------------------------------------------------

def _resume(paliers) -> str:
    return " · ".join("{0} à {1} : {2} %".format(_montant(p["min"]), "plus" if p["max"] is None else _montant(p["max"]),
                                                 _montant(p["taux"])) for p in paliers)


@frappe.whitelist(methods=["POST"])
def enregistrer(bareme: str, paliers, mode: str | None = None) -> dict:
    """Change les tranches d'un barème. L'ancien est annulé et gardé (qui a changé quoi, et quand) ; le nouveau le
    remplace. ⚠️ Tout ce que les clients ont gagné sur la période est recalculé avec les nouvelles tranches."""
    _garde(ecrire=True)
    nouveaux = valider_paliers(paliers)
    ancien = frappe.get_doc(BAREME, bareme)
    if ancien.docstatus != 1:
        frappe.throw(_("Ce barème n'est plus en vigueur. Rechargez la page."))
    avant = lire_paliers([l.as_dict() for l in ancien.palier_ristourne])
    mode_avant = mode_valide(ancien.get("mode_de_calcul"))
    mode = mode_valide(mode) if mode else mode_avant
    if avant == nouveaux and mode == mode_avant:
        return {"name": ancien.name, "change": False}
    ancien.flags.ignore_permissions = True
    ancien.cancel()
    doc = frappe.copy_doc(ancien)
    doc.amended_from = ancien.name
    doc.docstatus = 0
    doc.set("palier_ristourne", [])
    for ligne in _lignes(nouveaux):
        doc.append("palier_ristourne", ligne)
    doc.mode_de_calcul = mode
    doc.flags.ignore_permissions = True
    doc.insert(ignore_permissions=True)
    doc.submit()
    doc.add_comment("Info", "Barème modifié depuis la page Ristournes. Avant : {0} ({1}). Maintenant : {2} ({3})."
                    .format(_resume(avant), mode_avant.lower(), _resume(nouveaux), mode.lower()))
    return {"name": doc.name, "change": True}


@frappe.whitelist(methods=["POST"])
def lier(principal: str, compte: str) -> dict:
    """Compte désormais `compte` avec `principal` pour la ristourne (comptes_lies.py). N'enregistre que la liaison :
    la fiche du client n'est pas réenregistrée (ses autres contrôles n'ont rien à voir)."""
    _garde(ecrire=True)
    principal, compte = (principal or "").strip(), (compte or "").strip()
    for c in (principal, compte):
        if not c or not frappe.db.exists("Customer", c):
            frappe.throw(_("Choisissez le compte principal et le compte à lier."))
    comptes_lies.controler(compte, principal)
    frappe.db.set_value("Customer", compte, comptes_lies.CHAMP, principal)
    frappe.get_doc("Customer", compte).add_comment(
        "Info", "Ristourne : compté avec {0} depuis la page Ristournes (achats additionnés, cagnotte commune).".format(principal))
    return {"principal": principal, "compte": compte}


@frappe.whitelist(methods=["POST"])
def delier(compte: str) -> dict:
    """Le compte redevient seul pour la ristourne. Sa part des achats sort du calcul du compte principal."""
    _garde(ecrire=True)
    ancien = frappe.db.get_value("Customer", compte, comptes_lies.CHAMP)
    if not ancien:
        return {"compte": compte, "change": False}
    frappe.db.set_value("Customer", compte, comptes_lies.CHAMP, None)
    frappe.get_doc("Customer", compte).add_comment(
        "Info", "Ristourne : n'est plus compté avec {0} (page Ristournes).".format(ancien))
    return {"compte": compte, "change": True}


@frappe.whitelist(methods=["POST"])
def supprimer(bareme: str) -> dict:
    """Retire un barème. Il est ANNULÉ, jamais effacé : on garde qui l'a retiré, quand, et ses tranches.
    Ses clients retombent sur le barème de leur groupe s'il y en a un ; sinon ils ne gagnent plus rien sur la période.
    Les cagnottes déjà créées (années passées) ne bougent pas."""
    _garde(ecrire=True)
    doc = frappe.get_doc(BAREME, bareme)
    if doc.docstatus != 1:
        frappe.throw(_("Ce barème n'est plus en vigueur. Rechargez la page."))
    paliers = lire_paliers([l.as_dict() for l in doc.palier_ristourne])
    doc.flags.ignore_permissions = True
    doc.cancel()
    doc.add_comment("Info", "Barème supprimé depuis la page Ristournes. Il était : {0} ({1})."
                    .format(_resume(paliers), mode_valide(doc.get("mode_de_calcul")).lower()))
    return {"name": doc.name, "supprime": True}


def _deja_supprime(client, groupe, debut, fin) -> str | None:
    """Le dernier barème ANNULÉ du même client (ou groupe) sur la même période. Le nom d'un barème vient de ces
    quatre valeurs : pour en recréer un après une suppression, il faut partir de l'annulé (il prend alors « -1 »,
    « -2 »…), sinon le nom est déjà pris."""
    filtres = [["docstatus", "=", 2], ["valable_de", "=", debut], ["valable_jusquà", "=", fin]]
    filtres += [["client", "=", client]] if client else [["group_client", "=", groupe], ["client", "is", "not set"]]
    noms = frappe.get_all(BAREME, filters=filtres, order_by="creation desc", limit=1, pluck="name")
    return noms[0] if noms else None


@frappe.whitelist(methods=["POST"])
def creer(annee, paliers, groupe: str | None = None, client: str | None = None, mode: str | None = None) -> dict:
    """Un barème pour un groupe (ou un seul client) qui n'en a pas cette année-là."""
    _garde(ecrire=True)
    annee = cint(annee)
    groupe, client = (groupe or "").strip() or None, (client or "").strip() or None
    if not annee or bool(groupe) == bool(client):
        frappe.throw(_("Choisissez une année, et soit un groupe, soit un client."))
    if any((b["client"], b["groupe"]) == (client, None if client else groupe) for b in _baremes(annee)):
        frappe.throw(_("Un barème existe déjà pour {0} en {1}.").format(client or groupe, annee))
    doc = frappe.new_doc(BAREME)
    doc.client, doc.group_client = client, groupe
    doc.valable_de = f"{annee}-01-01"
    doc.set("valable_jusquà", f"{annee}-12-31")
    doc.mode_de_calcul = mode_valide(mode)
    doc.amended_from = _deja_supprime(client, None if client else groupe, doc.valable_de, f"{annee}-12-31")
    for ligne in _lignes(valider_paliers(paliers)):
        doc.append("palier_ristourne", ligne)
    doc.insert(ignore_permissions=True)
    doc.submit()
    return {"name": doc.name}


@frappe.whitelist(methods=["POST"])
def reconduire(annee) -> dict:
    """Recopie pour l'année suivante les barèmes de `annee` qui n'y ont pas encore leur pareil. Mêmes tranches : à
    lui de les changer ensuite. Sans cela, le 1er janvier, les clients ne cumulent plus rien sur leur fiche."""
    _garde(ecrire=True)
    annee = cint(annee)
    suivants = {(b["client"], b["groupe"]) for b in _baremes(annee + 1)}
    faits = []
    for b in _baremes(annee):
        if (b["client"], b["groupe"]) in suivants:
            continue
        doc = frappe.new_doc(BAREME)
        doc.client, doc.group_client = b["client"], b["groupe"]
        doc.valable_de = f"{annee + 1}-01-01"
        doc.set("valable_jusquà", f"{annee + 1}-12-31")
        doc.mode_de_calcul = b["mode"]
        doc.amended_from = _deja_supprime(b["client"], None if b["client"] else b["groupe"], doc.valable_de, f"{annee + 1}-12-31")
        for ligne in _lignes(b["paliers"]):
            doc.append("palier_ristourne", ligne)
        doc.insert(ignore_permissions=True)
        doc.submit()
        faits.append(doc.name)
    return {"annee": annee + 1, "crees": faits}


# ---------------------------------------------------------------------------
# Messages aux clients (SMS / e-mail) — messages_ristourne.py
# ---------------------------------------------------------------------------

TEXTE_MAX = 1000


def _texte(v) -> str:
    texte = "\n".join(l.rstrip() for l in str(v or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")).strip()
    if len(texte) > TEXTE_MAX:
        frappe.throw(_("Ce texte est trop long ({0} caractères, {1} au plus).").format(len(texte), TEXTE_MAX))
    return texte


@frappe.whitelist(methods=["POST"])
def apercu_message(quoi: str, texte: str | None = None, annee=None) -> dict:
    """Ce que donnerait `texte` (en cours de saisie) pour le client d'exemple : le message rendu et son coût en SMS.
    N'enregistre rien, n'envoie rien."""
    _garde(ecrire=True)
    if quoi not in M.CHAMPS:
        frappe.throw(_("Message inconnu."))
    annee = cint(annee) or getdate(nowdate()).year
    modele = _texte(texte) or M.DEFAUTS[quoi]
    rendu = M.rendre(modele, _valeurs_exemple(quoi, _gains(annee, _baremes(annee)), annee))
    return {"exemple": rendu, "analyse": M.analyser(rendu)}


@frappe.whitelist(methods=["POST"])
def regler_messages(valeurs) -> dict:
    """Enregistre le réglage des messages. Un texte vide, ou égal au texte d'origine, n'est pas gardé : le message
    suit alors le texte d'origine."""
    _garde(ecrire=True)
    if isinstance(valeurs, str):
        valeurs = frappe.parse_json(valeurs)
    change = []
    def poser(champ, valeur, dit):
        if (frappe.db.get_single_value(M.REGLAGE, champ) or "") in (valeur, str(valeur)):
            return
        frappe.db.set_single_value(M.REGLAGE, champ, valeur)
        change.append(dit)
    if "annuel_sms" in valeurs:
        oui = cint(valeurs["annuel_sms"])
        poser("rist_annuel_sms", "Oui" if oui else "Non", "SMS du 1er janvier : %s" % ("oui" if oui else "non"))
    if "annuel_email" in valeurs:
        oui = cint(valeurs["annuel_email"])
        if cint(frappe.db.get_single_value(M.REGLAGE, "rist_annuel_email")) != (1 if oui else 0):
            frappe.db.set_single_value(M.REGLAGE, "rist_annuel_email", 1 if oui else 0)
            change.append("e-mail du 1er janvier : %s" % ("oui" if oui else "non"))
    for quoi, cle, nom in ((M.ANNUEL, "annuel_texte", "texte du 1er janvier"), (M.SITUATION, "situation_texte", "texte « situation à ce jour »")):
        if cle in valeurs:
            texte = _texte(valeurs[cle])
            poser(M.CHAMPS[quoi], "" if texte == M.DEFAUTS[quoi] else texte, "%s modifié" % nom)
    if change:
        frappe.get_doc({"doctype": "Comment", "comment_type": "Info", "reference_doctype": M.REGLAGE,
                        "reference_name": M.REGLAGE, "content": "Messages de ristourne réglés depuis la page Ristournes : "
                        + " ; ".join(change) + "."}).insert(ignore_permissions=True)
    return {"change": change}


@frappe.whitelist()
def situation_client(client: str) -> dict:
    """Avant d'envoyer « sa situation à ce jour » à un client : le message tel qu'il partirait, et vers où."""
    _garde(ecrire=True)
    if not frappe.db.exists("Customer", client):
        frappe.throw(_("Client introuvable."))
    texte = M.texte_situation(client)
    return {"client": client, "nom": M._nom(client), "texte": texte, "analyse": M.analyser(texte),
            "numeros": R._customer_phones(client), "email": M.adresse_email(client), "refus_sms": M.refuse_les_sms(client),
            "simulation": M.simulation()}


@frappe.whitelist(methods=["POST"])
def envoyer_situation(client: str, texte: str, sms=0, email=0) -> dict:
    """Envoie au client le message qu'on vient de relire (jamais automatique). Trace sur sa fiche."""
    _garde(ecrire=True)
    if not frappe.db.exists("Customer", client):
        frappe.throw(_("Client introuvable."))
    texte = _texte(texte)
    if not texte:
        frappe.throw(_("Le message est vide."))
    if not (cint(sms) or cint(email)):
        frappe.throw(_("Choisissez SMS, e-mail, ou les deux."))
    out = {"sms": M.envoyer_sms(client, texte) if cint(sms) else None,
           "email": M.envoyer_email(client, M.sujet(M.SITUATION), texte) if cint(email) else None}
    dits = ["%s : %s" % (nom, out[cle]["etat"]) for cle, nom in (("sms", "SMS"), ("email", "e-mail")) if out[cle]]
    out["resume"] = " · ".join(dits)
    out["parti"] = any(M.parti(out[cle]) for cle in ("sms", "email"))
    if out["parti"] and not M.simulation():
        try:
            frappe.get_doc("Customer", client).add_comment(
                "Comment", "Ristourne — situation à ce jour envoyée (%s) :<br>%s"
                % (frappe.utils.escape_html(out["resume"]), frappe.utils.escape_html(texte).replace("\n", "<br>")))
        except Exception:
            frappe.log_error(title="Ristourne — trace du message impossible", message=frappe.get_traceback())
    return out
