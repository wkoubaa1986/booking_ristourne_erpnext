# -*- coding: utf-8 -*-
"""Comptes liés pour la ristourne (06/12/2026).

Sa demande : « est-ce que je peux grouper un ou plusieurs comptes au même calcul de ristourne, ils ont plusieurs
entités » puis « ajouter des liaisons sur les clients, le calcul devient la somme, et la valeur accordée s'enlève
par rapport à leur utilisation ».

Un client qui achète sous plusieurs fiches (plusieurs entités) : sur chaque fiche secondaire, le champ « Ristourne
comptée avec » désigne le COMPTE PRINCIPAL. Alors, pour tous ces comptes :
  - les achats (bons de livraison) sont ADDITIONNÉS pour le seuil et le taux ;
  - le barème est celui du compte principal (le sien, sinon celui de son groupe) ;
  - il y a UNE cagnotte commune : chaque remise prise par l'un des comptes la fait baisser pour tous ;
  - le 1er janvier, la cagnotte est créée sur le compte principal seulement.

Une liaison n'a qu'un niveau : un compte principal n'est lié à personne, un compte lié n'est le principal de personne.
Tout le reste du code passe par `principal()` et `membres()` : sans liaison, ils rendent le client lui-même.
"""
from __future__ import annotations

import frappe
from frappe import _

CHAMP = "custom_ristourne_avec"


def _pret() -> bool:
    """Le champ existe-t-il déjà ? (entre le déploiement du code et la migration, il n'y a pas de liaison)"""
    try:
        return bool(frappe.db.has_column("Customer", CHAMP))
    except Exception:
        return False


def principal(customer: str | None) -> str | None:
    """Le compte qui porte le barème et la cagnotte : le compte principal, ou le client lui-même."""
    if not customer or not _pret():
        return customer
    return frappe.db.get_value("Customer", customer, CHAMP) or customer


def membres(customer: str | None) -> list[str]:
    """Tous les comptes comptés ensemble, le principal en premier. Sans liaison : [le client]."""
    if not customer:
        return []
    if not _pret():
        return [customer]
    p = principal(customer)
    lies = frappe.get_all("Customer", filters={CHAMP: p, "name": ["!=", p]}, pluck="name", limit_page_length=0)
    return [p] + sorted(lies)


def carte() -> dict[str, str]:
    """{compte lié: compte principal} pour tout le fichier client (une seule lecture)."""
    if not _pret():
        return {}
    return dict(frappe.get_all("Customer", filters={CHAMP: ["is", "set"]}, fields=["name", CHAMP], as_list=True,
                               limit_page_length=0))


def familles() -> dict[str, list[str]]:
    """{compte principal: [comptes liés]}."""
    out: dict[str, list[str]] = {}
    for lie, chef in sorted(carte().items()):
        if lie != chef:
            out.setdefault(chef, []).append(lie)
    return out


def controler(compte: str | None, cible: str | None) -> None:
    """Refuse une liaison à plusieurs niveaux. `compte` peut être vide (fiche en cours de création)."""
    if not cible:
        return
    if compte and cible == compte:
        frappe.throw(_("Un compte ne peut pas être compté avec lui-même."))
    plus_haut = frappe.db.get_value("Customer", cible, CHAMP)
    if plus_haut:
        frappe.throw(_("{0} est déjà compté avec {1} : choisissez {1} comme compte principal.").format(cible, plus_haut))
    if compte and frappe.db.exists("Customer", {CHAMP: compte}):
        frappe.throw(_("D'autres comptes sont comptés avec {0} : il doit rester le compte principal.").format(compte))


def valider_client(doc, method=None):
    """Hook « validate » de la fiche Client."""
    if not _pret():
        return
    controler(None if doc.is_new() else doc.name, doc.get(CHAMP))
