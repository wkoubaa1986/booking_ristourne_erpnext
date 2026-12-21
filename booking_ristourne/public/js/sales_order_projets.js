// booking_ristourne — cagnotte « Projets » sur la commande (20/12/2026). Voir booking_ristourne/projets.py.
//
// Commande du CLIENT FINAL : une PERSONNE AUTORISÉE (direction + liste du réglage « Config Cagnotte Projets ») accorde la cagnotte —
// champ « Apporté par » sur le brouillon, bouton « 💼 Accorder une cagnotte » (brouillon ou commande validée),
// « Retirer la cagnotte accordée » sur une commande validée. Les autres lisent, ils ne peuvent rien accorder.
// Dessous : ce que le pro gagnera, recalculé à chaque changement des articles. Taux : direction seule.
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
  const ACCORDER = "💼 Accorder une cagnotte", RETIRER = "Retirer la cagnotte accordée";
  const e = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
  const oui = (v) => v === 1 || v === true || v === "Oui" || v === "Yes";
  const dt = (v) => `<span dir="ltr">${format_number(flt(v, 3), null, 3)} DT</span>`;
  let contexte = null;

  async function lireContexte() {
    if (!contexte) contexte = (await frappe.call({ method: `${API}.contexte` })).message || { groupes: [], taux: 0, direction: false, peut_accorder: false, accordeurs: "" };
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

  // La commande telle que le serveur doit la lire pour estimer le gain d'un apporteur donné.
  function docPour(frm, apporteur, taux) {
    return {
      [APPORTEUR]: apporteur, [TAUX]: taux, transaction_date: frm.doc.transaction_date,
      items: (frm.doc.items || []).filter((l) => l.item_code).map((l) => ({
        item_code: l.item_code, item_name: l.item_name, qty: l.qty, uom: l.uom, stock_uom: l.stock_uom,
        conversion_factor: l.conversion_factor, amount: l.amount, net_amount: l.net_amount,
        distributed_discount_amount: l.distributed_discount_amount,
      })),
    };
  }

  async function estimer(frm) {
    if (!frm.fields_dict[APPORTEUR]) return;
    const apporteur = frm.doc[APPORTEUR];
    if (!apporteur) { note(frm, ""); return; }
    const tour = (frm.__projet_tour = (frm.__projet_tour || 0) + 1);
    const doc = docPour(frm, apporteur, frm.doc[TAUX]);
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

  // ------------------------------------------------------------------ accorder / retirer (personnes autorisées)
  function filtresPros(frm, c) {
    return Object.assign({ disabled: 0, name: ["!=", frm.doc.customer || ""] },
      c.groupes.length ? { customer_group: ["in", c.groupes] } : {});
  }

  function accorder(frm, c) {
    let tour = 0;
    const d = new frappe.ui.Dialog({
      title: ACCORDER,
      fields: [
        { fieldname: "aide", fieldtype: "HTML", options: `<p class="text-muted" style="margin-bottom:12px">`
          + `Le client pro qui a apporté cette affaire gagne une part du hors taxe de cette commande. `
          + `Elle va dans sa cagnotte Projets une fois la commande livrée et payée.</p>` },
        { fieldname: "apporteur", fieldtype: "Link", options: "Customer", reqd: 1,
          label: "Client pro qui a apporté l’affaire", get_query: () => ({ filters: filtresPros(frm, c) }),
          onchange: () => apercu() },
        { fieldname: "taux", fieldtype: "Percent", label: "Sa part (% du hors taxe)", default: c.taux,
          read_only: c.direction ? 0 : 1, onchange: () => apercu() },
        { fieldname: "apercu", fieldtype: "HTML" },
      ],
      primary_action_label: "Accorder",
      async primary_action(v) {
        if (frm.doc.docstatus === 0) {
          // Brouillon : la décision se pose sur la commande ; c'est sa validation qui crée le projet.
          await frm.set_value(APPORTEUR, v.apporteur);
          if (c.direction && flt(v.taux) > 0) await frm.set_value(TAUX, flt(v.taux));
          d.hide();
          frappe.show_alert({ message: "Cagnotte accordée sur cette commande. Enregistrez-la.", indicator: "green" }, 7);
          return;
        }
        d.disable_primary_action();
        try {
          const r = (await frappe.call({ method: `${API}.accorder`, freeze: true,
            args: { sales_order: frm.doc.name, apporteur: v.apporteur, taux: v.taux } })).message || {};
          d.hide();
          const p = r.projet || {};
          frappe.show_alert({
            message: p.statut === "Disponible"
              ? `Cagnotte accordée à ${e(r.apporteur_nom)} : ${dt(p.libere)} disponibles tout de suite.`
              : `Cagnotte accordée à ${e(r.apporteur_nom)} : ${dt(flt(p.montant) > 0 ? p.montant : p.prevu)} en attente`
                + (p.motif ? ` (${e(p.motif.toLowerCase())}).` : "."),
            indicator: "green" }, 10);
          frm.reload_doc();
        } catch (erreur) {
          d.enable_primary_action();
        }
      },
    });
    async function apercu() {
      const apporteur = d.get_value("apporteur"), ici = ++tour;
      if (!apporteur) { d.fields_dict.apercu.$wrapper.html(""); return; }
      try {
        const r = (await frappe.call({ method: `${API}.estimer`,
          args: { doc: docPour(frm, apporteur, d.get_value("taux")) } })).message || {};
        if (ici === tour) d.fields_dict.apercu.$wrapper.html(r.note_html || "");
      } catch (erreur) {
        if (ici === tour) d.fields_dict.apercu.$wrapper.html("");
      }
    }
    d.show();
  }

  function retirerAccord(frm) {
    frappe.confirm(
      "Retirer la cagnotte accordée sur cette commande ? Le projet reste dans le relevé du client pro, marqué « Annulé ».",
      async () => {
        const r = (await frappe.call({ method: `${API}.retirer`, freeze: true, args: { sales_order: frm.doc.name } })).message || {};
        const du = flt(r.solde && r.solde.a_regulariser);
        if (du > 0) {
          frappe.msgprint({ title: "Cagnotte retirée", indicator: "orange",
            message: `${e(r.apporteur_nom)} avait déjà utilisé cette cagnotte : il reste ${dt(du)} à régulariser avec lui.` });
        } else frappe.show_alert({ message: `Cagnotte retirée à ${e(r.apporteur_nom)}.`, indicator: "orange" }, 7);
        frm.reload_doc();
      });
  }

  function boutons(frm, c, pro) {
    frm.remove_custom_button(ACCORDER);
    frm.remove_custom_button(RETIRER);
    if (!c.peut_accorder || frm.doc.docstatus === 2 || !frm.doc.customer) return;
    if (frm.doc[APPORTEUR]) {
      // Brouillon : il suffit de vider le champ. Commande validée : le bouton.
      if (frm.doc.docstatus === 1) frm.add_custom_button(RETIRER, () => retirerAccord(frm));
    } else if (!pro) frm.add_custom_button(ACCORDER, () => accorder(frm, c));
  }

  async function preparer(frm) {
    if (!frm.fields_dict[APPORTEUR]) return;
    const c = await lireContexte();
    frm.set_query(APPORTEUR, () => ({ filters: filtresPros(frm, c) }));
    // Sur la commande d'un client pro lui-même, le champ n'a pas de sens : il reste caché (sauf s'il est rempli).
    // Qui n'est pas autorisé à accorder ne voit le champ que rempli, et ne le modifie jamais.
    const pro = c.groupes.includes(frm.doc.customer_group);
    frm.toggle_display(APPORTEUR, !!frm.doc[APPORTEUR] || (c.peut_accorder && !pro));
    frm.set_df_property(APPORTEUR, "read_only", c.peut_accorder && frm.doc.docstatus === 0 ? 0 : 1);
    boutons(frm, c, pro);
    // Le taux : la direction seule le change ; les autres le lisent.
    frm.set_df_property(TAUX, "read_only", c.direction && frm.doc.docstatus === 0 ? 0 : 1);
    frm.set_df_property(TAUX, "description", c.direction ? `Réglage : ${c.taux} %. Vide = le réglage.` : "");
  }

  frappe.ui.form.on("Sales Order", {
    refresh(frm) { preparer(frm); bandeau(frm); estimer(frm); },
    [APPORTEUR](frm) {
      if (!frm.doc[APPORTEUR] && flt(frm.doc[TAUX])) frm.set_value(TAUX, 0);
      preparer(frm);
      estimer(frm);
    },
    customer: preparer,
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
