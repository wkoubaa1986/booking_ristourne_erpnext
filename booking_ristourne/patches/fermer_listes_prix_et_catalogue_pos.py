# -*- coding: utf-8 -*-
"""06/12/2026 — deux fermetures demandées par le gérant.

1. « Liste prix documents » : le rôle Invité perd le droit de lire et d'imprimer. Toutes les listes de prix, celles
   des professionnels comprises, étaient lisibles sans connexion (noms devinables). Le client garde ses listes
   depuis sa fiche et l'équipe envoie un lien à clé ou un PDF : voir `booking_ristourne.listes_prix`.
2. L'utilisateur du catalogue (catalogue.pos@aquaworld.com) ne sert plus : « désactive-le ». Compte désactivé, ses
   sessions fermées. Rien n'est supprimé : il se réactive d'une case à cocher.
"""
import frappe

DOCTYPE = "Liste prix documents"
UTILISATEUR = "catalogue.pos@aquaworld.com"


def execute():
    retirer_invite()
    desactiver_catalogue()


def retirer_invite() -> int:
    avant = frappe.db.count("Custom DocPerm", {"parent": DOCTYPE, "role": "Guest"}) \
        + frappe.db.count("DocPerm", {"parent": DOCTYPE, "role": "Guest"})
    frappe.db.delete("Custom DocPerm", {"parent": DOCTYPE, "role": "Guest"})
    frappe.db.delete("DocPerm", {"parent": DOCTYPE, "role": "Guest"})
    frappe.clear_cache(doctype=DOCTYPE)
    return avant


def desactiver_catalogue() -> bool:
    if not frappe.db.exists("User", UTILISATEUR) or not frappe.db.get_value("User", UTILISATEUR, "enabled"):
        return False
    frappe.db.set_value("User", UTILISATEUR, "enabled", 0)
    try:
        from frappe.sessions import clear_sessions

        clear_sessions(user=UTILISATEUR, force=True)
    except Exception:
        frappe.db.delete("Sessions", {"user": UTILISATEUR})
    frappe.clear_cache(user=UTILISATEUR)
    return True
