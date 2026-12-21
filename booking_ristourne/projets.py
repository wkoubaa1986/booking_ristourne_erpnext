"""Cagnotte « Projets » — un client pro qui nous APPORTE un client final (demande du 20/12/2026).

« J'ai des clients B2B (technicien, quincaillerie, compte pro, grand rayon) qui sont des fois des porteurs de
projet : je veux leur accorder 15 % de la valeur hors taxe de la vente, dans la limite de la réduction qu'ils
ont par article. » — puis : « ça doit se voir pour les utilisateurs lorsqu'ils vont l'appliquer, voir ce qui est
disponible ; dans la fiche client un onglet où on trace ce qu'on a donné, où elle est appliquée, elle vient de
quelle commande ; lorsqu'on applique, ça devient une remise directe sur sa commande, en plus de la ristourne. »

LE CIRCUIT
1. Sur la commande du CLIENT FINAL, une PERSONNE DÉSIGNÉE accorde la cagnotte : « Apporté par » (un client pro)
   sur le brouillon, ou le bouton « 💼 Accorder une cagnotte » sur une commande déjà validée (`accorder`).
   « La cagnotte ne s'accorde que manuellement, ceux qui l'accordent c'est paramétrable » (20/12) : la direction
   + la liste « Qui peut accorder » du réglage « Config Cagnotte Projets » (onglet « Relances, partenaires et
   réglages », 21/12). Rien n'est jamais accordé tout seul.
2. À la validation : un « Projet Apporte » naît, « En attente », avec le montant prévu.
3. À chaque bon de livraison validé (ou retour) de cette commande : le montant GAGNÉ est recalculé sur ce qui
   est réellement livré — par ligne, le plus petit entre taux × HT vendu et (HT vendu − prix pro HT).
4. Commande livrée ET payée : le projet passe « Disponible » (tâche horaire `liberer`).
5. Sur une commande DU PRO, « Utiliser la cagnotte Projets » pose le disponible en remise directe, EN PLUS de la
   ristourne ; la validation écrit un « Projet Utilise » (annulation = supprimé).

DEUX JOURNAUX, RIEN D'AUTRE : « Projet Apporte » (ce qu'on a donné, de quelle commande) et « Projet Utilise »
(où c'est appliqué). Disponible = libéré − utilisé. Aucune écriture comptable : c'est une remise commerciale.

La main-d’œuvre et la livraison sont exclues selon les groupes de prix_services. Les bundles sont évalués
sur la ligne vendue, sans compter leurs composants. Sans tarif pro ou sans écart positif, le gain est nul.

Fonctions PURES (testées sans base) : `commission_ligne`, `facteur_ht`, `choisir_prix`, `calculer_lignes`,
`solde_de`, `lire_groupes`, `est_oui`, `peut_accorder_de`.
"""
from __future__ import annotations

import json
from collections import Counter
from html import escape

import frappe
from frappe.utils import add_months, cint, flt, formatdate, getdate, now_datetime, nowdate

APPORTE = "Projet Apporte"
UTILISE = "Projet Utilise"
REGLAGES = "Config Cagnotte Projets"       # réglage à part, ouvert depuis l'onglet « Relances, partenaires et réglages »
ACCORDEURS = "AquaWorld Accordeur Projet"      # table du réglage : qui peut accorder une cagnotte
CHAMP_ACCORDEURS = "projets_accordeurs"

# Champs de la commande client
CHAMP_APPORTEUR = "custom_apporte_par"
CHAMP_TAUX = "custom_taux_projet"
CHAMP_CHOIX = "custom_appliquer_projets"
CHAMP_APPLIQUE = "custom_projets_applied_amount"
CHAMP_RISTOURNE = "custom_ristourne_applied_amount"

ATTENTE, DISPONIBLE, ANNULE = "En attente", "Disponible", "Annulé"
TOL = 0.0005
DIRECTION = "System Manager"

DEFAUTS = {
    "projets_taux": 15.0,
    "projets_groupes": "Technicien\nQuincaillerie\nCompte Pro\nPro Grand Rayon",
    "projets_mois_nouveau": 12,
}


# ---------------------------------------------------------------------------
# Fonctions pures
# ---------------------------------------------------------------------------

def _r(valeur, decimales=3) -> float:
    """Arrondi qui ne dépend pas du site : `flt(x, 3)` rend 0 hors site, donc dans les tests."""
    return round(flt(valeur), decimales)


def est_oui(valeur) -> bool:
    return valeur in (1, True, "1", "Oui", "Yes")


def lire_groupes(texte) -> list:
    """Les groupes de clients « pros », un par ligne. PURE."""
    return [g.strip() for g in str(texte or "").replace(",", "\n").splitlines() if g.strip()]


def facteur_ht(montant_affiche, net, remise_repartie=0.0, tva=None) -> float:
    """Ce qu'il faut multiplier à un prix de LISTE (toujours TTC) pour l'avoir hors taxe. PURE.

    `tva` : la TVA (%) de la fiche article — la règle de la maison (marge_minimale : HT = TTC ÷ (1 + TVA)), qui vaut
    aussi pour une commande exonérée, dont les lignes sont déjà hors taxe. Inconnue (None) : on la déduit de la
    ligne, `amount` TTC contre `net_amount` HT ; la remise globale de la commande (ristourne…), répartie sur les
    lignes, baisse aussi `net_amount` : on la remet avant de comparer, sinon elle passerait pour de la taxe."""
    if tva is not None and flt(tva) >= 0:
        return 1.0 / (1.0 + flt(tva) / 100.0)
    montant_affiche, brut = abs(flt(montant_affiche)), abs(flt(net)) + abs(flt(remise_repartie))
    if montant_affiche < TOL or brut < TOL:
        return 1.0
    return min(1.0, brut / montant_affiche)


def commission_ligne(ht, prix_pro_ht, taux) -> float:
    """Ce que rapporte UNE ligne à l'apporteur. PURE.

    `ht` : le hors taxe réellement vendu (négatif pour un retour) ; `prix_pro_ht` : ce que la même quantité aurait
    coûté au pro, hors taxe (None = pas de prix pro → rien). Le plus petit entre taux × HT et (HT − prix pro),
    jamais négatif : il nous reste toujours au moins ce qu'on aurait gagné en lui vendant à lui."""
    ht = flt(ht)
    if prix_pro_ht is None or abs(ht) < TOL or flt(taux) <= 0:
        return 0.0
    signe = -1.0 if ht < 0 else 1.0
    vendu, pro = abs(ht), abs(flt(prix_pro_ht))
    return signe * _r(max(0.0, min(vendu * flt(taux) / 100.0, vendu - pro)))


def choisir_prix(prix, article, modele, unite, unite_stock, facteur, jour):
    """Le prix unitaire du pro pour une ligne, dans l'unité de la ligne ; None s'il n'en a pas. PURE.

    `prix` : lignes « Item Price » de SA liste ({item_code, uom, price_list_rate, valid_from, valid_upto}).
    Dans l'ordre : l'article puis son modèle ; l'unité de la ligne puis l'unité de stock (convertie) puis un prix
    sans unité ; à égalité le prix le plus récent."""
    jour = getdate(jour) if jour else None

    def valable(p):
        if flt(p.get("price_list_rate")) <= 0:
            return False
        if jour and p.get("valid_from") and getdate(p["valid_from"]) > jour:
            return False
        if jour and p.get("valid_upto") and getdate(p["valid_upto"]) < jour:
            return False
        return True

    for code in (article, modele):
        if not code:
            continue
        candidats = [p for p in prix if p.get("item_code") == code and valable(p)]
        if not candidats:
            continue
        candidats.sort(key=lambda p: str(p.get("valid_from") or ""), reverse=True)
        for p in candidats:
            if unite and p.get("uom") == unite:
                return flt(p["price_list_rate"])
        for p in candidats:
            if not p.get("uom") or p.get("uom") == unite_stock:
                return flt(p["price_list_rate"]) * (flt(facteur) or 1.0)
        return flt(candidats[0]["price_list_rate"])
    return None


def calculer_lignes(lignes, prix, taux, jour=None) -> dict:
    """Le détail et le total de la commission sur des lignes de commande ou de bon de livraison. PURE.

    `lignes` : {item_code, item_name, modele, service, tva, qty, uom, stock_uom, conversion_factor, amount,
    net_amount, distributed_discount_amount}. Rend {montant, ht, lignes:[{article, nom, qte, ht, prix_pro_ht, commission,
    motif}]} ; `motif` dit pourquoi une ligne est plafonnée ou ne donne rien."""
    out, total, ht_total = [], 0.0, 0.0
    for l in lignes or []:
        ht, qte = flt(l.get("net_amount")), flt(l.get("qty"))
        if abs(ht) < TOL and abs(qte) < TOL:
            continue
        ht_total += ht
        ligne = {"article": l.get("item_code"), "nom": l.get("item_name") or l.get("item_code"), "qte": qte,
                 "ht": _r(ht), "prix_pro_ht": None, "commission": 0.0, "motif": ""}
        if l.get("service"):
            ligne["motif"] = "service"
        else:
            unitaire = choisir_prix(prix, l.get("item_code"), l.get("modele"), l.get("uom"), l.get("stock_uom"),
                                    l.get("conversion_factor"), jour)
            if unitaire is None:
                ligne["motif"] = "sans_prix_pro"
            else:
                pro_ht = abs(qte) * unitaire * facteur_ht(l.get("amount"), ht, l.get("distributed_discount_amount"),
                                                          l.get("tva"))
                ligne["prix_pro_ht"] = _r(pro_ht)
                ligne["commission"] = commission_ligne(ht, pro_ht, taux)
                plein = _r(abs(ht) * flt(taux) / 100.0)
                if abs(ligne["commission"]) < TOL:
                    ligne["motif"] = "sans_remise"
                elif abs(ligne["commission"]) < plein - TOL:
                    ligne["motif"] = "plafonne"
        total += ligne["commission"]
        out.append(ligne)
    return {"montant": _r(total), "ht": _r(ht_total), "lignes": out}


def peut_accorder_de(utilisateur, roles, designes) -> bool:
    """Accorder une cagnotte est une décision : la direction, et les personnes désignées dans le réglage."""
    return DIRECTION in (roles or ()) or bool(utilisateur) and utilisateur in set(designes or ())


def solde_de(libere, utilise, attente=0.0) -> dict:
    """La cagnotte d'un pro. PURE. `a_regulariser` : utilisé au-delà du libéré (projet annulé ou retourné après coup)."""
    libere, utilise = _r(libere), _r(utilise)
    return {"libere": libere, "utilise": utilise, "en_attente": _r(attente),
            "disponible": _r(max(0.0, libere - utilise)), "a_regulariser": _r(max(0.0, utilise - libere))}


# ---------------------------------------------------------------------------
# Réglages
# ---------------------------------------------------------------------------

def _reglage_brut(champ):
    """La valeur enregistrée, ou None si le réglage n'a JAMAIS été enregistré (≠ 0 choisi par lui)."""
    rows = frappe.db.sql("SELECT value FROM `tabSingles` WHERE doctype=%s AND field=%s", (REGLAGES, champ))
    return rows[0][0] if rows else None


def reglages() -> dict:
    def lire(champ):
        brut = _reglage_brut(champ)
        return DEFAUTS[champ] if brut is None else brut

    return {"taux": flt(lire("projets_taux")), "groupes": lire_groupes(lire("projets_groupes")),
            "mois_nouveau": cint(lire("projets_mois_nouveau"))}


def poser_defauts():
    """after_migrate : pose les valeurs de départ tant qu'un champ n'a aucune ligne enregistrée. Le premier
    enregistrement du réglage écrirait sinon 0 partout (fonction éteinte sans décision)."""
    if not frappe.db.exists("DocType", REGLAGES):
        return
    meta = frappe.get_meta(REGLAGES)
    for champ, valeur in DEFAUTS.items():
        if meta.has_field(champ) and _reglage_brut(champ) is None:
            frappe.db.set_single_value(REGLAGES, champ, valeur, update_modified=False)


def _direction() -> bool:
    return DIRECTION in frappe.get_roles()


def accordeurs() -> list:
    """Les utilisateurs désignés dans le réglage « Config Cagnotte Projets » (la direction n'a pas à y figurer)."""
    if not frappe.db.exists("DocType", ACCORDEURS):
        return []
    return frappe.get_all(ACCORDEURS, filters={"parent": REGLAGES, "parenttype": REGLAGES, "parentfield": CHAMP_ACCORDEURS},
                          pluck="utilisateur", order_by="idx")


def peut_accorder(utilisateur=None) -> bool:
    utilisateur = utilisateur or frappe.session.user
    return peut_accorder_de(utilisateur, frappe.get_roles(utilisateur), accordeurs())


def _noms_accordeurs() -> str:
    noms = [frappe.db.get_value("User", u, "full_name") or u for u in accordeurs()]
    return ", ".join(noms) if noms else "la direction"


def _exiger_accordeur(action="accorder"):
    if not peut_accorder():
        frappe.throw("Cagnotte Projets : vous n'êtes pas autorisé à %s une cagnotte. Demandez à : %s."
                     % (action, _noms_accordeurs()), frappe.PermissionError)


# ---------------------------------------------------------------------------
# Lecture des prix et des lignes
# ---------------------------------------------------------------------------

def _prix_de_la_liste(liste, articles) -> list:
    articles = sorted({a for a in articles if a})
    if not liste or not articles:
        return []
    return frappe.db.sql(
        "SELECT item_code, uom, price_list_rate, valid_from, valid_upto FROM `tabItem Price` "
        "WHERE price_list=%(liste)s AND selling=1 AND item_code IN %(articles)s AND COALESCE(customer, '')=''",
        {"liste": liste, "articles": tuple(articles)}, as_dict=True,
    )


def _fiches_articles(codes) -> dict:
    codes = sorted({c for c in codes if c})
    if not codes:
        return {}
    rows = frappe.db.sql("SELECT name, variant_of, item_group FROM `tabItem` WHERE name IN %(codes)s",
                         {"codes": tuple(codes)}, as_dict=True)
    return {r["name"]: r for r in rows}


def _tva_des_articles(codes) -> dict:
    """{article: TVA en %} d'après le modèle de taxes de la fiche article (le premier) ; absent si elle n'en a pas."""
    codes = sorted({c for c in codes if c})
    if not codes:
        return {}
    rows = frappe.db.sql(
        "SELECT it.parent AS article, it.idx, it.item_tax_template AS modele, "
        "(SELECT COALESCE(SUM(d.tax_rate), 0) FROM `tabItem Tax Template Detail` d WHERE d.parent=it.item_tax_template) AS taux "
        "FROM `tabItem Tax` it WHERE it.parenttype='Item' AND it.parent IN %(codes)s ORDER BY it.parent, it.idx",
        {"codes": tuple(codes)}, as_dict=True)
    out = {}
    for r in rows:
        out.setdefault(r["article"], flt(r["taux"]))
    return out


def _preparer(lignes) -> tuple:
    """Complète des lignes (commande ou BL) par ce que dit la fiche article ; rend (lignes, codes à chercher)."""
    from customization_app import prix_services

    fiches = _fiches_articles([l.get("item_code") for l in lignes])
    groupes = prix_services.groupes_services() if fiches else set()
    tva = _tva_des_articles(list(fiches) + [f.get("variant_of") for f in fiches.values()])
    out, codes = [], set()
    for l in lignes:
        code = l.get("item_code")
        fiche = fiches.get(code) or {}
        modele = fiche.get("variant_of")
        # Même périmètre que prix_services.est_service, avec les fiches lues en une requête.
        service = fiche.get("item_group") in groupes and code not in prix_services.HORS_REGLE
        ligne = dict(l, modele=modele, service=service, tva=tva.get(code, tva.get(modele)))
        out.append(ligne)
        codes.update([code, modele])
    return out, codes


def liste_du_pro(apporteur) -> str:
    from booking_ristourne.catalogue_client import liste_de_prix_du_client

    return liste_de_prix_du_client(apporteur)


def calculer(apporteur, lignes, taux, jour=None) -> dict:
    """La commission d'un apporteur sur des lignes (dicts ou lignes de document)."""
    # Un dict (ligne SQL, JSON du formulaire) d'abord : `frappe._dict` répond None à tout attribut inconnu.
    lignes = [dict(l) if isinstance(l, dict) else l.as_dict() for l in (lignes or [])]
    lignes, codes = _preparer(lignes)
    liste = liste_du_pro(apporteur)
    resultat = calculer_lignes(lignes, _prix_de_la_liste(liste, codes), taux, jour)
    resultat["liste"] = liste
    return resultat


def _lignes_livrees(commande) -> list:
    """Les lignes des bons de livraison VALIDÉS de la commande, retours compris (négatifs)."""
    return frappe.db.sql(
        "SELECT d.item_code, d.item_name, d.qty, d.uom, d.stock_uom, d.conversion_factor, d.amount, d.net_amount, "
        "d.distributed_discount_amount, n.name AS bl, n.posting_date FROM `tabDelivery Note Item` d "
        "JOIN `tabDelivery Note` n ON n.name=d.parent "
        "WHERE n.docstatus=1 AND d.against_sales_order=%s ORDER BY n.posting_date, n.name, d.idx",
        (commande,), as_dict=True,
    )


# ---------------------------------------------------------------------------
# Cagnotte d'un pro
# ---------------------------------------------------------------------------

def solde(client, hors_commande=None) -> dict:
    """Libéré, utilisé, disponible, en attente. `hors_commande` : ne pas compter ce que CETTE commande a déjà pris."""
    if not client:
        return solde_de(0, 0, 0)
    libere = frappe.db.sql(
        "SELECT COALESCE(SUM(montant_libere), 0) FROM `tabProjet Apporte` WHERE apporteur=%s AND statut=%s",
        (client, DISPONIBLE))[0][0]
    attente = frappe.db.sql(
        "SELECT COALESCE(SUM(CASE WHEN montant > 0 THEN montant ELSE montant_prevu END), 0) "
        "FROM `tabProjet Apporte` WHERE apporteur=%s AND statut=%s", (client, ATTENTE))[0][0]
    utilise = frappe.db.sql(
        "SELECT COALESCE(SUM(montant), 0) FROM `tabProjet Utilise` WHERE customer=%s AND COALESCE(sales_order, '') != %s",
        (client, hors_commande or "\x00"))[0][0]
    return solde_de(libere, utilise, attente)


def _dt(montant) -> str:
    return ("%.3f" % _r(montant)).replace(".", ",") + " DT"


# ---------------------------------------------------------------------------
# Commande du CLIENT FINAL : « Apporté par »
# ---------------------------------------------------------------------------

def _dernier_achat(client, avant, depuis, sauf_apporteur):
    """Le dernier bon de livraison du client dans la fenêtre, hors commandes déjà apportées par le même pro."""
    rows = frappe.db.sql(
        "SELECT n.posting_date FROM `tabDelivery Note` n WHERE n.customer=%(client)s AND n.docstatus=1 "
        "AND n.is_return=0 AND n.posting_date >= %(depuis)s AND n.posting_date < %(avant)s "
        "AND NOT EXISTS (SELECT 1 FROM `tabDelivery Note Item` d JOIN `tabProjet Apporte` p "
        "  ON p.sales_order=d.against_sales_order AND p.apporteur=%(apporteur)s AND p.statut != %(annule)s "
        "  WHERE d.parent=n.name) "
        "ORDER BY n.posting_date DESC LIMIT 1",
        {"client": client, "depuis": depuis, "avant": avant, "apporteur": sauf_apporteur, "annule": ANNULE})
    return rows[0][0] if rows else None


def _controler_apporteur(doc, conf):
    apporteur = doc.get(CHAMP_APPORTEUR)
    if apporteur == doc.customer:
        frappe.throw("« Apporté par » : un client ne peut pas s'apporter lui-même. Videz le champ.")
    from booking_ristourne import comptes_lies

    if apporteur in (comptes_lies.membres(doc.customer) or []):
        frappe.throw("« Apporté par » : %s et ce client sont des comptes liés (même ristourne). Videz le champ." % apporteur)
    groupe = frappe.db.get_value("Customer", apporteur, "customer_group")
    if conf["groupes"] and groupe not in conf["groupes"]:
        frappe.throw("« Apporté par » : %s est dans le groupe « %s ». Seuls les clients pros (%s) apportent un projet."
                     % (apporteur, groupe or "—", ", ".join(conf["groupes"])))
    if conf["mois_nouveau"] > 0:
        jour = getdate(doc.transaction_date or nowdate())
        dernier = _dernier_achat(doc.customer, jour, add_months(jour, -conf["mois_nouveau"]), apporteur)
        if dernier:
            message = ("Ce client a déjà acheté chez nous le %s : ce n'est pas un nouveau client (règle des %d mois)."
                       % (formatdate(dernier), conf["mois_nouveau"]))
            if not _direction():
                frappe.throw(message + " Seule la direction peut lui attribuer un apporteur.")
            frappe.msgprint(message + " Vous êtes de la direction : l'apporteur est gardé.", indicator="orange", alert=True)


def _valider_source(doc, avant):
    apporteur = doc.get(CHAMP_APPORTEUR)
    if not apporteur:
        if avant and avant.get(CHAMP_APPORTEUR):
            _exiger_accordeur("retirer")
        if flt(doc.get(CHAMP_TAUX)):
            doc.set(CHAMP_TAUX, 0)
        return
    conf = reglages()
    # Une commande corrigée (« Amend ») reprend la décision déjà prise sur celle qu'elle remplace.
    reference = avant or (doc.get("amended_from") and frappe.db.get_value(
        "Sales Order", doc.amended_from, [CHAMP_APPORTEUR, "customer"], as_dict=True))
    change = not reference or reference.get(CHAMP_APPORTEUR) != apporteur or reference.customer != doc.customer
    if change:
        # Accorder est un geste voulu, fait par une personne désignée — jamais une conséquence de la saisie.
        _exiger_accordeur()
        _controler_apporteur(doc, conf)
    taux = flt(doc.get(CHAMP_TAUX))
    ancien = flt(avant.get(CHAMP_TAUX)) if avant else 0.0
    if taux <= 0:
        doc.set(CHAMP_TAUX, conf["taux"])
    elif abs(taux - conf["taux"]) > TOL and abs(taux - ancien) > TOL and not _direction():
        # Un autre taux que celui du réglage : la direction seule le pose ; un taux déjà enregistré est gardé.
        doc.set(CHAMP_TAUX, ancien if ancien > 0 else conf["taux"])
        frappe.msgprint("Le taux du projet est fixé par la direction : %s %% gardé." % ("%g" % flt(doc.get(CHAMP_TAUX))),
                        indicator="orange", alert=True)
    if flt(doc.get(CHAMP_TAUX)) > 100:
        frappe.throw("Le taux du projet ne peut pas dépasser 100 %.")


# ---------------------------------------------------------------------------
# Commande DU PRO : utiliser la cagnotte
# ---------------------------------------------------------------------------

def _valider_utilisation(doc):
    if not doc.meta.has_field(CHAMP_APPLIQUE):
        return
    if not est_oui(doc.get(CHAMP_CHOIX)):
        if flt(doc.get(CHAMP_APPLIQUE)):
            doc.set(CHAMP_APPLIQUE, 0)
        return
    demande = _r(doc.get(CHAMP_APPLIQUE))
    # Jamais plus que la remise que porte vraiment la commande, une fois la ristourne retirée.
    place = max(0.0, flt(doc.get("discount_amount")) - flt(doc.get(CHAMP_RISTOURNE)))
    if demande > place + TOL:
        demande = _r(place)
        doc.set(CHAMP_APPLIQUE, demande)
    if demande <= TOL:
        return
    disponible = solde(doc.customer, hors_commande=doc.name)["disponible"]
    if demande > disponible + TOL:
        frappe.throw("Cagnotte Projets : %s demandés pour %s disponibles. Repassez « Utiliser la cagnotte Projets » "
                     "à Non puis à Oui pour recalculer." % (_dt(demande), _dt(disponible)))


def valider_commande(doc, method=None):
    """Sales Order · validate."""
    if doc.docstatus == 2 or not doc.meta.has_field(CHAMP_APPORTEUR):
        return
    avant = doc.get_doc_before_save()
    if avant and avant.docstatus == 1:
        return          # commande déjà validée : rien ne se recalcule
    _valider_source(doc, avant)
    _valider_utilisation(doc)


def _utilisation_de(commande):
    return frappe.db.get_value(UTILISE, {"sales_order": commande}, "name")


def _consommer(doc):
    if not doc.meta.has_field(CHAMP_APPLIQUE) or not est_oui(doc.get(CHAMP_CHOIX)):
        return
    montant = _r(doc.get(CHAMP_APPLIQUE))
    if montant <= TOL:
        return
    # Deux commandes du même pro validées en même temps : la seconde attend la première.
    frappe.db.sql("SELECT name FROM `tabCustomer` WHERE name=%s FOR UPDATE", (doc.customer,))
    disponible = solde(doc.customer, hors_commande=doc.name)["disponible"]
    if montant > disponible + TOL:
        frappe.throw("Cagnotte Projets : %s demandés pour %s disponibles. Remettez la commande en brouillon et "
                     "recalculez la remise." % (_dt(montant), _dt(disponible)))
    existant = _utilisation_de(doc.name)
    if existant:
        frappe.db.set_value(UTILISE, existant, {"montant": montant, "customer": doc.customer}, update_modified=False)
        return
    frappe.get_doc({"doctype": UTILISE, "customer": doc.customer, "sales_order": doc.name, "company": doc.company,
                    "posting_date": now_datetime(), "montant": montant}).insert(ignore_permissions=True)


# ---------------------------------------------------------------------------
# Le projet apporté : naissance, recalcul, libération
# ---------------------------------------------------------------------------

def _projet_de(commande):
    return frappe.db.get_value(APPORTE, {"sales_order": commande}, "name")


def _creer_projet(doc):
    apporteur = doc.get(CHAMP_APPORTEUR)
    if not apporteur:
        return
    taux = flt(doc.get(CHAMP_TAUX)) or reglages()["taux"]
    prevu = calculer(apporteur, doc.get("items"), taux, doc.transaction_date)
    valeurs = {
        "apporteur": apporteur, "sales_order": doc.name, "client_final": doc.customer,
        "client_final_nom": doc.customer_name, "date_commande": doc.transaction_date, "company": doc.company,
        "taux": taux, "liste_prix": prevu["liste"], "statut": ATTENTE, "montant_prevu": prevu["montant"],
        "montant": 0, "montant_libere": 0, "ht_livre": 0, "libere_le": None, "motif": "Pas encore livré",
        "detail": json.dumps(prevu["lignes"], ensure_ascii=False),
    }
    existant = _projet_de(doc.name)
    if existant:
        projet = frappe.get_doc(APPORTE, existant)
        projet.update(valeurs)
        projet.save(ignore_permissions=True)
    else:
        frappe.get_doc(dict(valeurs, doctype=APPORTE)).insert(ignore_permissions=True)


def apres_validation(doc, method=None):
    """Sales Order · on_submit : le projet du client final naît ; la cagnotte du pro est consommée."""
    if not doc.meta.has_field(CHAMP_APPORTEUR):
        return
    _creer_projet(doc)
    _consommer(doc)


def _trace(doc, texte):
    """Une ligne dans le fil de la commande : qui a accordé / retiré, et quand."""
    try:
        doc.add_comment("Comment", texte)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Cagnotte Projets : trace sur %s" % doc.name)


def _taux_demande(taux, conf) -> float:
    """Le taux d'une commande : celui du réglage ; un autre taux n'est posé que par la direction."""
    taux = flt(taux)
    if taux <= 0 or (abs(taux - conf["taux"]) > TOL and not _direction()):
        taux = conf["taux"]
    if taux > 100:
        frappe.throw("Le taux du projet ne peut pas dépasser 100 %.")
    return taux


@frappe.whitelist()
def accorder(sales_order, apporteur, taux=None) -> dict:
    """Commande DÉJÀ validée du client final : une personne désignée accorde la cagnotte au pro qui l'a apportée.
    (Sur un brouillon, elle remplit « Apporté par » : la validation fait le reste.)"""
    _exiger_accordeur()
    doc = frappe.get_doc("Sales Order", sales_order)
    doc.check_permission("read")
    if doc.docstatus != 1:
        frappe.throw("Cette commande n'est pas validée : remplissez « Apporté par » puis enregistrez-la.")
    if not apporteur or not frappe.db.exists("Customer", apporteur):
        frappe.throw("Choisissez le client pro qui a apporté cette affaire.")
    existant = _projet_de(doc.name)
    if existant:
        deja = frappe.db.get_value(APPORTE, existant, ["statut", "apporteur"], as_dict=True)
        if deja.statut != ANNULE:
            frappe.throw("Une cagnotte est déjà accordée sur cette commande, à %s. Retirez-la d'abord." % deja.apporteur)
    conf = reglages()
    taux = _taux_demande(taux, conf)
    if taux <= 0:
        frappe.throw("La cagnotte Projets est éteinte (taux à 0 dans « Relances, partenaires et réglages » → Cagnotte Projets).")
    doc.set(CHAMP_APPORTEUR, apporteur)
    doc.set(CHAMP_TAUX, taux)
    _controler_apporteur(doc, conf)
    doc.db_set({CHAMP_APPORTEUR: apporteur, CHAMP_TAUX: taux})
    _creer_projet(doc)
    nom = _projet_de(doc.name)
    liberer([nom])          # déjà livrée et payée : disponible tout de suite
    projet = frappe.get_doc(APPORTE, nom)
    pro = frappe.db.get_value("Customer", apporteur, "customer_name") or apporteur
    _trace(doc, "💼 Cagnotte Projets accordée à %s (%s %% du hors taxe) par %s."
           % (escape(pro), "%g" % taux, escape(frappe.utils.get_fullname(frappe.session.user))))
    return {"projet": _projet_public(projet), "apporteur": apporteur, "apporteur_nom": pro}


@frappe.whitelist()
def retirer(sales_order) -> dict:
    """Commande validée : la cagnotte accordée par erreur est retirée (trace gardée, état « Annulé »).
    Ce que le pro en avait déjà utilisé reste dans son relevé, « à régulariser »."""
    _exiger_accordeur("retirer")
    doc = frappe.get_doc("Sales Order", sales_order)
    doc.check_permission("read")
    if doc.docstatus != 1:
        frappe.throw("Cette commande n'est pas validée : videz « Apporté par » puis enregistrez-la.")
    nom = _projet_de(doc.name)
    apporteur = doc.get(CHAMP_APPORTEUR) or (frappe.db.get_value(APPORTE, nom, "apporteur") if nom else None)
    if not apporteur:
        frappe.throw("Aucune cagnotte n'est accordée sur cette commande.")
    qui = frappe.utils.get_fullname(frappe.session.user)
    if nom:
        frappe.db.set_value(APPORTE, nom, {"statut": ANNULE, "montant": 0, "montant_libere": 0,
                                           "motif": "Retirée par %s le %s" % (qui, formatdate(nowdate()))})
    doc.db_set({CHAMP_APPORTEUR: None, CHAMP_TAUX: 0})
    pro = frappe.db.get_value("Customer", apporteur, "customer_name") or apporteur
    _trace(doc, "💼 Cagnotte Projets retirée à %s par %s." % (escape(pro), escape(qui)))
    return {"apporteur": apporteur, "apporteur_nom": pro, "solde": solde(apporteur)}


def avant_annulation(doc, method=None):
    """Sales Order · before_cancel : le projet est annulé (trace gardée) ; l'utilisation est rendue."""
    projet = _projet_de(doc.name)
    if projet:
        frappe.db.set_value(APPORTE, projet, {"statut": ANNULE, "montant": 0, "montant_libere": 0,
                                               "motif": "Commande annulée"})
    for nom in frappe.get_all(UTILISE, filters={"sales_order": doc.name}, pluck="name"):
        frappe.delete_doc(UTILISE, nom, ignore_permissions=True, force=1)


def recalculer(nom_projet) -> dict:
    """Le montant gagné, d'après les bons de livraison validés de la commande (retours déduits)."""
    projet = frappe.get_doc(APPORTE, nom_projet)
    if projet.statut == ANNULE:
        return {"montant": 0.0}
    lignes = _lignes_livrees(projet.sales_order)
    jour = lignes[-1]["posting_date"] if lignes else projet.date_commande
    resultat = calculer(projet.apporteur, lignes, projet.taux, jour)
    montant = max(0.0, resultat["montant"])
    valeurs = {"montant": montant, "ht_livre": resultat["ht"], "liste_prix": resultat["liste"]}
    if lignes:
        valeurs["detail"] = json.dumps(resultat["lignes"], ensure_ascii=False)
    if projet.statut == DISPONIBLE:
        valeurs["montant_libere"] = montant         # un retour après coup diminue ce qui est donné
    frappe.db.set_value(APPORTE, nom_projet, valeurs)
    return dict(resultat, montant=montant)


def bl_change(doc, method=None):
    """Delivery Note · on_submit / on_cancel : recalcule les projets des commandes livrées par ce bon."""
    commandes = sorted({l.against_sales_order for l in doc.get("items") or [] if l.get("against_sales_order")})
    if not commandes:
        return
    for nom in frappe.get_all(APPORTE, filters={"sales_order": ["in", commandes], "statut": ["!=", ANNULE]}, pluck="name"):
        recalculer(nom)


def _restes_par_commande() -> dict:
    """{commande: ce que le client doit encore dessus} d'après le suivi des dettes (relance des paiements)."""
    from customization_app import api

    restes = {}
    for client in api.get_relance_clients().get("clients") or []:
        for c in (client.get("dette_livree") or {}).get("commandes") or []:
            du = flt(c.get("livree")) + flt(c.get("non_livree")) + flt(c.get("a_rapprocher"))
            if c.get("commande") and du > TOL:
                restes[c["commande"]] = restes.get(c["commande"], 0.0) + du
    return restes


def _factures_soldees(commande) -> bool:
    """La commande est facturée en entier et il ne reste rien à payer sur ses factures (retenue à la source,
    règlement saisi sur la facture : `advance_paid` de la commande ne le voit pas)."""
    restes = frappe.db.sql(
        "SELECT si.name, si.outstanding_amount FROM `tabSales Invoice` si WHERE si.docstatus=1 AND si.is_return=0 "
        "AND EXISTS (SELECT 1 FROM `tabSales Invoice Item` sii WHERE sii.parent=si.name AND sii.sales_order=%s)",
        (commande,))
    return bool(restes) and all(flt(r[1]) <= 0.01 for r in restes)


def etat_de_la_commande(commande, restes) -> str:
    """'' si la commande est livrée et payée ; sinon la raison de l'attente, en clair."""
    so = frappe.db.get_value(
        "Sales Order", commande,
        ["docstatus", "status", "per_delivered", "per_billed", "advance_paid", "grand_total", "rounded_total",
         "disable_rounded_total"],
        as_dict=True)
    if not so or so.docstatus != 1:
        return "Commande annulée"
    if flt(so.per_delivered) < 99.99 and so.status not in ("Completed", "Closed"):
        return "Pas encore livré en entier"
    total = flt(so.grand_total) if cint(so.disable_rounded_total) or not flt(so.rounded_total) else flt(so.rounded_total)
    if flt(so.advance_paid) < total - 0.01 and not (flt(so.per_billed) >= 99.99 and _factures_soldees(commande)):
        return "Paiement pas encore enregistré"
    reste = _r(restes.get(commande))
    if reste > 0.01:
        return "Le client doit encore %s" % _dt(reste)
    return ""


def liberer(projets=None) -> dict:
    """Tâche horaire : un projet livré et payé devient « Disponible ». Rend {liberes, en_attente}."""
    filtres = {"statut": ATTENTE}
    if projets:
        filtres["name"] = ["in", list(projets)]
    noms = frappe.get_all(APPORTE, filters=filtres, pluck="name")
    if not noms:
        return {"liberes": [], "en_attente": 0}
    restes, liberes = _restes_par_commande(), []
    for nom in noms:
        try:
            commande = frappe.db.get_value(APPORTE, nom, "sales_order")
            montant = recalculer(nom)["montant"]
            motif = etat_de_la_commande(commande, restes)
            if motif == "Commande annulée":
                frappe.db.set_value(APPORTE, nom, {"statut": ANNULE, "montant": 0, "montant_libere": 0, "motif": motif})
            elif motif:
                frappe.db.set_value(APPORTE, nom, "motif", motif)
            else:
                frappe.db.set_value(APPORTE, nom, {"statut": DISPONIBLE, "montant_libere": montant,
                                                   "libere_le": now_datetime(), "motif": ""})
                liberes.append(nom)
        except Exception:
            frappe.log_error(frappe.get_traceback(), "Cagnotte Projets : libération de %s" % nom)
    return {"liberes": liberes, "en_attente": len(noms) - len(liberes)}


# ---------------------------------------------------------------------------
# Lecture : commande, relevé du pro
# ---------------------------------------------------------------------------

def _note_disponible(s) -> str:
    if s["disponible"] <= TOL and s["en_attente"] <= TOL and s["a_regulariser"] <= TOL:
        return ""
    couleur = "#2e7d32" if s["disponible"] > TOL else "#8d6e63"
    lignes = ["<div>Disponible : <b>%s</b></div>" % escape(_dt(s["disponible"]))]
    if s["en_attente"] > TOL:
        lignes.append("<div>En attente (projets pas encore livrés ou payés) : <b>%s</b></div>" % escape(_dt(s["en_attente"])))
    if s["utilise"] > TOL:
        lignes.append("<div>Déjà utilisé : <b>%s</b></div>" % escape(_dt(s["utilise"])))
    if s["a_regulariser"] > TOL:
        lignes.append("<div style='color:#b71c1c'>À régulariser (utilisé au-delà du gagné) : <b>%s</b></div>"
                      % escape(_dt(s["a_regulariser"])))
    return ("<div style='border:1px solid #eee;border-left:4px solid %s;padding:10px 12px;border-radius:6px;"
            "background:#fafafa;'><div style='font-weight:600;color:%s;margin-bottom:6px;'>Cagnotte Projets "
            "(clients apportés)</div><div style='font-size:13px;line-height:1.6;'>%s</div></div>"
            % (couleur, couleur, "".join(lignes)))


@frappe.whitelist()
def contexte() -> dict:
    """Pour le formulaire de la commande : qui peut être apporteur, à quel taux, et si l'utilisateur est de la direction."""
    conf = reglages()
    return {"groupes": conf["groupes"], "taux": conf["taux"], "direction": _direction(),
            "peut_accorder": peut_accorder(), "accordeurs": _noms_accordeurs()}


@frappe.whitelist()
def disponible_pour_commande(customer=None, sales_order=None) -> dict:
    """Ce que le pro peut utiliser sur CETTE commande (ce qu'elle a déjà pris n'est pas compté deux fois)."""
    if not customer or not frappe.has_permission("Sales Order", "read"):
        return dict(solde_de(0, 0, 0), note_html="", visible=False)
    s = solde(customer, hors_commande=sales_order if sales_order and frappe.db.exists("Sales Order", sales_order) else None)
    return dict(s, note_html=_note_disponible(s),
                visible=s["disponible"] > TOL or s["en_attente"] > TOL or s["a_regulariser"] > TOL)


@frappe.whitelist()
def estimer(doc) -> dict:
    """Commande du client final en cours de saisie : ce que l'apporteur gagnerait, ligne par ligne."""
    if not frappe.has_permission("Sales Order", "read"):
        frappe.throw("Non autorisé", frappe.PermissionError)
    doc = frappe._dict(json.loads(doc) if isinstance(doc, str) else doc)
    apporteur = doc.get(CHAMP_APPORTEUR)
    if not apporteur or not frappe.db.exists("Customer", apporteur):
        return {"montant": 0.0, "lignes": [], "note_html": ""}
    conf = reglages()
    taux = flt(doc.get(CHAMP_TAUX)) or conf["taux"]
    resultat = calculer(apporteur, doc.get("items") or [], taux, doc.get("transaction_date"))
    nom = frappe.db.get_value("Customer", apporteur, "customer_name") or apporteur
    motifs = Counter(l["motif"] for l in resultat["lignes"])
    precisions = []
    if not resultat["lignes"]:
        precisions.append("Aucun article à calculer pour le moment.")
    if motifs["service"]:
        precisions.append("La main-d’œuvre et la livraison sont exclues.")
    for motif, raison in (("sans_prix_pro", "sans tarif pro"), ("sans_remise", "au tarif pro ou en dessous"),
                          ("plafonne", "avec un gain limité à la remise pro")):
        nombre = motifs[motif]
        if nombre:
            precisions.append("%d ligne%s %s." % (nombre, "s" if nombre > 1 else "", raison))
    detail = "<br><span style='color:#666'>%s</span>" % escape(" ".join(precisions)) if precisions else ""
    resultat["taux"] = taux
    resultat["note_html"] = (
        "<div style='border:1px solid #eee;border-left:4px solid #1565c0;padding:10px 12px;border-radius:6px;"
        "background:#fafafa;'><div style='font-weight:600;color:#1565c0;margin-bottom:4px;'>Projet apporté par %s</div>"
        "<div style='font-size:13px;line-height:1.6;'>Il gagnera environ <b>%s</b> (%s %% du hors taxe, liste « %s »), "
        "dans sa cagnotte Projets, une fois la commande livrée et payée.%s</div></div>"
        % (escape(nom), escape(_dt(resultat["montant"])), "%g" % taux, escape(resultat["liste"] or "—"),
           detail))
    return resultat


def _projet_public(p) -> dict:
    return {"nom": p.name, "commande": p.sales_order, "client": p.client_final_nom or p.client_final,
            "date": str(p.date_commande) if p.date_commande else None, "statut": p.statut, "taux": flt(p.taux),
            "prevu": _r(p.montant_prevu), "montant": _r(p.montant), "libere": _r(p.montant_libere),
            "libere_le": str(p.libere_le)[:10] if p.libere_le else None, "ht": _r(p.ht_livre),
            "motif": p.motif or ""}


def _releve(client, avec_detail=False) -> dict:
    champs = ["name", "sales_order", "client_final", "client_final_nom", "date_commande", "statut", "taux",
              "montant_prevu", "montant", "montant_libere", "libere_le", "ht_livre", "motif"]
    if avec_detail:
        champs.append("detail")
    projets = frappe.get_all(APPORTE, filters={"apporteur": client}, fields=champs,
                             order_by="date_commande desc, creation desc", limit_page_length=500)
    utilisations = frappe.get_all(UTILISE, filters={"customer": client}, fields=["name", "sales_order", "posting_date", "montant"],
                                  order_by="posting_date desc", limit_page_length=500)
    donnes = []
    for p in projets:
        ligne = _projet_public(p)
        if avec_detail:
            try:
                ligne["detail"] = json.loads(p.detail or "[]")
            except ValueError:
                ligne["detail"] = []
        donnes.append(ligne)
    return {
        "solde": solde(client),
        "donnes": donnes,
        "utilises": [{"nom": u.name, "commande": u.sales_order, "date": str(u.posting_date)[:10] if u.posting_date else None,
                      "montant": _r(u.montant)} for u in utilisations],
        "regle": {"taux": reglages()["taux"]},
    }


@frappe.whitelist()
def releve(customer) -> dict:
    """Le relevé complet d'un pro, pour les employés (commande, fiche du client dans le Desk)."""
    if not customer or not frappe.has_permission("Customer", "read", customer):
        frappe.throw("Non autorisé", frappe.PermissionError)
    out = _releve(customer, avec_detail=True)
    out["client"] = {"code": customer, "nom": frappe.db.get_value("Customer", customer, "customer_name") or customer}
    out["direction"] = _direction()
    return out


@frappe.whitelist(allow_guest=True)
def releve_fiche(token=None) -> dict:
    """Le même relevé pour le pro lui-même, dans sa fiche client (limité à SON jeton, sans le détail par article)."""
    from booking_ristourne.catalogue_client import _client_du_token

    client = _client_du_token(token)
    out = _releve(client)
    out["concerne"] = bool(out["donnes"] or out["utilises"]) or (
        frappe.db.get_value("Customer", client, "customer_group") in reglages()["groupes"])
    return out


@frappe.whitelist()
def de_la_commande(sales_order) -> dict:
    """Pour le bandeau de la commande : le projet qu'elle porte (client final) et ce qu'elle a utilisé (pro)."""
    if not sales_order or not frappe.has_permission("Sales Order", "read", sales_order):
        frappe.throw("Non autorisé", frappe.PermissionError)
    out = {"projet": None, "utilise": None}
    nom = _projet_de(sales_order)
    if nom:
        p = frappe.get_doc(APPORTE, nom)
        out["projet"] = dict(_projet_public(p), apporteur=p.apporteur,
                             apporteur_nom=frappe.db.get_value("Customer", p.apporteur, "customer_name") or p.apporteur)
    u = frappe.db.get_value(UTILISE, {"sales_order": sales_order}, ["name", "montant", "posting_date"], as_dict=True)
    if u:
        out["utilise"] = {"nom": u.name, "montant": _r(u.montant), "date": str(u.posting_date)[:10] if u.posting_date else None}
    return out


@frappe.whitelist()
def verifier_maintenant(customer=None) -> dict:
    """Direction : ne pas attendre la tâche horaire pour libérer ce qui est livré et payé."""
    frappe.only_for(DIRECTION)
    projets = frappe.get_all(APPORTE, filters={"apporteur": customer, "statut": ATTENTE}, pluck="name") if customer else None
    if customer and not projets:
        return {"liberes": [], "en_attente": 0}
    return liberer(projets)
