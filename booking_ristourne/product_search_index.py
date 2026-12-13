"""Index de product-search tenu à jour à chaque changement d'article (travail n° 24, 13/12/2026).

Avant : product-search ne suivait ERPNext que par synchronisations périodiques (15 min, vecteurs à l'heure, complète
à 02:00) et gardait à vie le code d'un article renommé ou supprimé (Ad-25L, renommé Ad-MB-25L le 23/11). Désormais
ERPNext le prévient tout de suite : création ou modification (`upsert`), renommage (`rename`), suppression
(`delete`). product-search relit l'article dans ERPNext avant d'agir ; les synchronisations périodiques restent son
filet de sécurité.

Contrat (proposé par Codex le 13/12 15:19 UTC, à confirmer par le service) :
    POST {product_search_webhook_url}/sync/webhook/erpnext, APRÈS validation de la transaction
    corps   {"event_id": "<uuid>", "event": "upsert" | "delete" | "rename", "item_code": "...", "old_item_code": "..."}
    en-têtes X-Timestamp = secondes Unix ; X-Signature = HMAC-SHA256 hexadécimal de « <X-Timestamp>.<corps brut> »

Réglages (site_config.json) — TOUS LES DEUX obligatoires, sinon rien n'est envoyé :
    product_search_webhook_url      URL de base du service à prévenir. Volontairement distincte de
                                    `product_search_url` : le dev appelle la recherche de la PROD, il ne doit
                                    jamais lui envoyer ses propres articles.
    product_search_webhook_secret   secret partagé avec le service (jamais dans un dépôt)

Rien ici ne doit gêner l'enregistrement d'un article : toute erreur (Redis absent, service injoignable, refus) est
journalisée (« Index product-search ») et avalée.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid

import frappe
import requests

CHEMIN = "/sync/webhook/erpnext"
DELAIS = (3, 10)  # connexion, lecture (secondes)
TITRE_ERREUR = "Index product-search"


def _reglages() -> tuple[str, str] | None:
    url = (frappe.conf.get("product_search_webhook_url") or "").strip().rstrip("/")
    secret = frappe.conf.get("product_search_webhook_secret") or ""
    return (url, secret) if url and secret else None


def signer(secret: str, horodatage: str, corps: bytes) -> str:
    return hmac.new(secret.encode(), horodatage.encode() + b"." + corps, hashlib.sha256).hexdigest()


def evenement(type_evenement: str, code: str, ancien: str | None = None) -> dict:
    corps = {"event_id": str(uuid.uuid4()), "event": type_evenement, "item_code": code}
    if ancien:
        corps["old_item_code"] = ancien
    return corps


def code_indexe(doc) -> str:
    """product-search range les variantes sous leur modèle : c'est le modèle qu'il faut relire."""
    return doc.get("variant_of") or doc.name


def _desactive() -> bool:
    f = frappe.flags
    return bool(f.in_install or f.in_migrate or f.in_patch or f.in_uninstall)


def _mettre_en_file(evt: dict) -> None:
    """Une file courte, APRÈS le commit (un enregistrement annulé n'envoie rien). Un `upsert` déjà en attente pour
    le même code n'est pas dédoublé : product-search relira l'état courant une seule fois."""
    if _desactive() or not _reglages():
        return
    try:
        options = {}
        if evt["event"] == "upsert":
            options = {"job_id": f"product_search_index::upsert::{evt['item_code']}", "deduplicate": True}
        frappe.enqueue("booking_ristourne.product_search_index.envoyer", queue="short", timeout=60,
                       enqueue_after_commit=True, evt=evt, **options)
    except Exception:
        # Redis indisponible : enqueue lève AVANT le commit. L'article doit s'enregistrer quand même ;
        # la synchronisation périodique de product-search rattrapera.
        frappe.log_error(title=TITRE_ERREUR, message=f"Mise en file impossible : {json.dumps(evt)}\n"
                                                     f"{frappe.get_traceback()}")


def envoyer(evt: dict) -> bool:
    """Tâche de fond : un appel signé, sans nouvel essai (le filet périodique du service suffit)."""
    reglages = _reglages()
    if not reglages:
        return False
    url, secret = reglages
    corps = json.dumps(evt, separators=(",", ":"), ensure_ascii=False).encode()
    horodatage = str(int(time.time()))
    try:
        reponse = requests.post(url + CHEMIN, data=corps, timeout=DELAIS, headers={
            "Content-Type": "application/json",
            "X-Timestamp": horodatage,
            "X-Signature": signer(secret, horodatage, corps),
        })
        if 200 <= reponse.status_code < 300:
            return True
        frappe.log_error(title=TITRE_ERREUR,
                         message=f"HTTP {reponse.status_code} pour {corps.decode()}\n{(reponse.text or '')[:500]}")
    except Exception as exc:
        frappe.log_error(title=TITRE_ERREUR, message=f"{url}{CHEMIN} injoignable pour {corps.decode()}\n{exc}")
    return False


# ── Événements de l'article (hooks.py → doc_events « Item ») ──────────────────

def apres_enregistrement(doc, method=None):
    _mettre_en_file(evenement("upsert", code_indexe(doc)))


def apres_renommage(doc, method=None, old=None, new=None, merge=False):
    if doc.get("variant_of"):
        # Une variante renommée : son modèle (seul indexé) change de contenu, pas de code.
        _mettre_en_file(evenement("upsert", doc.variant_of))
    elif old and new and old != new:
        _mettre_en_file(evenement("rename", new, ancien=old))


def a_la_suppression(doc, method=None):
    if doc.get("variant_of"):
        _mettre_en_file(evenement("upsert", doc.variant_of))
    else:
        _mettre_en_file(evenement("delete", doc.name))
