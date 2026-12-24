"""Aperçu de la fiche client (/fiche_client) par un employé, sans code SMS (24/12/2026).

Demande de la direction : depuis la fiche d'un client du bureau, tout employé ouvre « ce que le client voit ».

Trois règles :

1. LE JETON D'APERÇU N'EST PAS UNE SESSION DE CLIENT. Il vit sous une autre clé de cache, porte un préfixe, et ne
   vaut que dans le navigateur de l'employé qui l'a demandé (même compte connecté au bureau). Copié ailleurs, envoyé
   à un client ou ouvert après la déconnexion de l'employé, il ne donne rien.
2. LE DROIT EST CELUI DE LA FICHE DU BUREAU : qui peut lire la fiche « Client » peut en ouvrir l'aperçu — un
   partenaire qui ne voit que ses clients n'ouvre donc que les siens.
3. L'APERÇU NE COMPTE PAS COMME UNE VISITE DU CLIENT : rien n'est écrit dans le journal de la fiche
   (« Ristourne Dashboard Logging »), que lisent le tableau « Clients Pro » et ses alertes. L'aperçu s'ouvre aussi
   pour un client dont l'accès est décoché (la page le dit), pour contrôler sa fiche avant de la lui ouvrir.
"""
from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import generate_hash

PREFIXE = "apercu."
CLE = "session_apercu_"
DUREE = 3600  # une heure, comme la session d'un client
DRAPEAU = "apercu_fiche_client"


def est_un_apercu(token) -> bool:
    return isinstance(token, str) and token.startswith(PREFIXE)


def client_de_l_apercu(token: str) -> str:
    """Le client d'un jeton d'aperçu, pour l'employé qui l'a ouvert ; sinon AuthenticationError."""
    session = frappe.cache().get_value(CLE + token)
    if not isinstance(session, dict) or not session.get("client") \
            or session.get("utilisateur") != frappe.session.user:
        frappe.throw(_("Aperçu terminé. Rouvrez-le depuis la fiche du client."), frappe.AuthenticationError)
    frappe.local.flags[DRAPEAU] = session["utilisateur"]
    return session["client"]


def en_cours() -> str | None:
    """L'employé qui regarde, si la requête en cours est un aperçu (posé par client_de_l_apercu)."""
    drapeaux = getattr(frappe.local, "flags", None)
    return (drapeaux or {}).get(DRAPEAU) or None


def _exiger_un_employe(customer: str) -> str:
    utilisateur = frappe.session.user
    if utilisateur == "Guest" or frappe.db.get_value("User", utilisateur, "user_type") != "System User":
        frappe.throw(_("Réservé au personnel."), frappe.PermissionError)
    if not customer or not frappe.db.exists("Customer", customer):
        frappe.throw(_("Client introuvable."), frappe.DoesNotExistError)
    frappe.has_permission("Customer", "read", doc=customer, throw=True)
    return utilisateur


def creer_jeton(customer: str) -> str:
    utilisateur = _exiger_un_employe(customer)
    token = PREFIXE + generate_hash(length=32)
    frappe.cache().set_value(CLE + token, {"client": customer, "utilisateur": utilisateur}, expires_in_sec=DUREE)
    return token


@frappe.whitelist()
def ouvrir(customer: str):
    """Ouvre /fiche_client pour ce client, comme il la voit. Appelé par un lien du bureau (nouvel onglet)."""
    token = creer_jeton(customer)
    frappe.local.response["type"] = "redirect"
    frappe.local.response["location"] = "/fiche_client?token=" + token
