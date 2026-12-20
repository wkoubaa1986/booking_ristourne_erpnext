// booking_ristourne — cagnotte « Projets » sur la commande (20/12/2026). Voir booking_ristourne/projets.py.
//
// Commande du CLIENT FINAL : le champ « Apporté par » (clients pros seulement) et, dessous, ce que le pro
// gagnera — recalculé à chaque changement des articles. Le taux n'est modifiable que par la direction.
// Commande DU PRO : le bandeau dit ce que la cagnotte retire de cette commande (le choix lui-même vit dans le
// bloc de paiement, avec la ristourne ; c'est le Client Script « Ristourne » qui pose la remise).
// Commande validée : bandeau figé — le projet né de cette commande, ou la cagnotte qu'elle a utilisée.
//
// Ce fichier ne pose AUCUNE remise. ⚠️ doctype_js est servi depuis le meta de formulaire mis en cache :
// `bench --site <site> clear-cache` après toute évolution.
(function () {
  const API = "booking_ristourne.projets";
  const APPORTEUR = "custom_apporte_par", TAUX = "custom_taux_projet", NOTE = "custom_projet_note";
  const CHOIX = "custom_appliquer_projets", APPLIQUE = "custom_projets_applied_amount", DISPONIBLE = "custom_projets_disponible";
  const CLASSE = "projets-bandeau";
  const e = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
  const oui = (v) => v === 1 || v === true || v === "Oui" || v === "Yes";
  const dt = (v) => `<span dir="ltr">${format_number(flt(v, 3), null, 3)} DT</span>`;
  let contexte = null;

  async function lireContexte() {
    if (!contexte) contexte = (await frappe.call({ method: `${API}.contexte` })).message || { groupes: [], taux: 0, direction: false };
    return contexte;
  }

  async function ouvrirCagnotte(client) {
    const module = await import(`/assets/booking_ristourne/js/cagnotte_projets.js?v=${encodeURIComponent(window._version_number || "")}`);
    module.ouvrir(client);
  }

  // ------------------------------------------------------------------ bandeau (un seul bloc à nous)
  function retirer(frm) {
    const $box = frm.layout && frm.layout.message;
    if (!$box) return;
    $box.find("." + CLASSE).closest(".form-message").remove();
    if ($box.children().length === 0) $box.addClass("hidden");
  }
  function poser(frm, html, couleur) {
    retirer(frm);
    frm.layout.show_message(`<span class="${CLASSE}">${html}</span>`, couleur, true);
    frm.layout.message.find(`.${CLASSE} a[data-cagnotte]`).on("click", function (ev) {
      ev.preventDefault();
      ouvrirCagnotte($(this).attr("data-cagnotte"));
    });
  }
  const voir = (client, texte) => `<a href="#" data-cagnotte="${e(client)}">${e(texte)}</a>`;

  function bandeau(frm) {
    if (frm.is_new()) { retirer(frm); return; }
    if (frm.doc.docstatus === 0) {
      const p = flt(frm.doc[APPLIQUE]);
      if (oui(frm.doc[CHOIX]) && p > 0) {
        poser(frm, `💼 <b>Cagnotte Projets en cours d’application : ${dt(p)}</b> — posée en remise, en plus de la ristourne ; `
          + `elle ne sera retirée de sa cagnotte qu’à la validation. ${voir(frm.doc.customer, "Voir sa cagnotte")}`, "blue");
      } else retirer(frm);
      return;
    }
    const commande = frm.doc.name;
    frappe.call({ method: `${API}.de_la_commande`, args: { sales_order: commande } }).then((r) => {
      if (frm.doc.name !== commande) return;
      const m = r.message || {}, morceaux = [];
      let couleur = "green";
      if (m.projet) {
        const p = m.projet;
        if (p.statut === "Disponible") {
          morceaux.push(`🤝 <b>Projet apporté par ${e(p.apporteur_nom)} : ${dt(p.libere)} versés dans sa cagnotte</b>`
            + (p.libere_le ? ` le ${e(frappe.datetime.str_to_user(p.libere_le))}` : ""));
        } else if (p.statut === "En attente") {
          couleur = "orange";
          morceaux.push(`🤝 <b>Projet apporté par ${e(p.apporteur_nom)} : ${dt(flt(p.montant) > 0 ? p.montant : p.prevu)} en attente</b>`
            + (p.motif ? ` — ${e(p.motif.toLowerCase())}` : ""));
        } else {
          couleur = "grey";
          morceaux.push(`🤝 Projet apporté par ${e(p.apporteur_nom)} : annulé`);
        }
        morceaux[morceaux.length - 1] += ` · ${voir(p.apporteur, "Voir sa cagnotte")}`;
      }
      if (m.utilise) {
        morceaux.push(`💼 <b>Cagnotte Projets utilisée sur cette commande : ${dt(m.utilise.montant)}</b> · ${voir(frm.doc.customer, "Voir sa cagnotte")}`);
      }
      if (morceaux.length) poser(frm, morceaux.join("<br>"), couleur); else retirer(frm);
    }).catch(() => retirer(frm));
  }

  // ------------------------------------------------------------------ « Apporté par » et ce qu'il gagnera
  function note(frm, html) {
    if (!frm.fields_dict[NOTE]) return;
    frm.set_df_property(NOTE, "options", html || "");
    frm.refresh_field(NOTE);
  }

  async function estimer(frm) {
    if (!frm.fields_dict[APPORTEUR]) return;
    const apporteur = frm.doc[APPORTEUR];
    if (!apporteur) { note(frm, ""); return; }
    const tour = (frm.__projet_tour = (frm.__projet_tour || 0) + 1);
    const doc = {
      [APPORTEUR]: apporteur, [TAUX]: frm.doc[TAUX], transaction_date: frm.doc.transaction_date,
      items: (frm.doc.items || []).filter((l) => l.item_code).map((l) => ({
        item_code: l.item_code, item_name: l.item_name, qty: l.qty, uom: l.uom, stock_uom: l.stock_uom,
        conversion_factor: l.conversion_factor, amount: l.amount, net_amount: l.net_amount,
        distributed_discount_amount: l.distributed_discount_amount,
      })),
    };
    try {
      const r = (await frappe.call({ method: `${API}.estimer`, args: { doc } })).message || {};
      if (tour !== frm.__projet_tour || frm.doc[APPORTEUR] !== apporteur) return;
      note(frm, r.note_html || "");
    } catch (erreur) {
      note(frm, `<div class="text-warning">Le gain de l’apporteur n’a pas pu être calculé. Enregistrez la commande pour réessayer.</div>`);
    }
  }
  function plusTard(frm) {
    if (!frm.fields_dict[APPORTEUR] || !frm.doc[APPORTEUR]) return;
    clearTimeout(frm.__projet_timer);
    frm.__projet_timer = setTimeout(() => estimer(frm), 500);
  }

  async function preparer(frm) {
    if (!frm.fields_dict[APPORTEUR]) return;
    const c = await lireContexte();
    frm.set_query(APPORTEUR, () => ({
      filters: Object.assign({ disabled: 0, name: ["!=", frm.doc.customer || ""] },
        c.groupes.length ? { customer_group: ["in", c.groupes] } : {}),
    }));
    // Sur la commande d'un client pro lui-même, le champ n'a pas de sens : il reste caché (sauf s'il est rempli).
    const pro = c.groupes.includes(frm.doc.customer_group);
    frm.toggle_display(APPORTEUR, !pro || !!frm.doc[APPORTEUR]);
    // Le taux : la direction seule le change ; les autres le lisent.
    frm.set_df_property(TAUX, "read_only", c.direction && frm.doc.docstatus === 0 ? 0 : 1);
    frm.set_df_property(TAUX, "description", c.direction ? `Réglage : ${c.taux} %. Vide = le réglage.` : "");
  }

  frappe.ui.form.on("Sales Order", {
    refresh(frm) { preparer(frm); bandeau(frm); estimer(frm); },
    [APPORTEUR](frm) {
      if (!frm.doc[APPORTEUR] && flt(frm.doc[TAUX])) frm.set_value(TAUX, 0);
      estimer(frm);
    },
    [TAUX]: plusTard,
    customer_group: preparer,
    transaction_date: plusTard,
    total: plusTard,
    discount_amount(frm) { plusTard(frm); bandeau(frm); },
    [CHOIX]: bandeau,
    [APPLIQUE]: bandeau,
  });
  frappe.ui.form.on("Sales Order Item", Object.fromEntries(
    ["item_code", "qty", "rate", "amount", "uom", "items_remove"].map((k) => [k, plusTard])
  ));
})();
