// booking_ristourne — fiche d'un client : bouton « Cagnotte Projets » (20/12/2026).
// Affiché pour un client pro (groupes du réglage) ou pour tout client qui a déjà une cagnotte. Le relevé est le
// même que depuis la commande : ce qu'on lui a donné, de quelle commande, où il l'a utilisé.
// ⚠️ doctype_js : `bench --site <site> clear-cache` après toute évolution.
(function () {
  const API = "booking_ristourne.projets";
  let contexte = null;
  frappe.ui.form.on("Customer", {
    async refresh(frm) {
      if (frm.is_new()) return;
      const client = frm.doc.name;
      try {
        if (!contexte) contexte = (await frappe.call({ method: `${API}.contexte` })).message || { groupes: [] };
        let montrer = (contexte.groupes || []).includes(frm.doc.customer_group);
        if (!montrer) {
          const s = (await frappe.call({ method: `${API}.disponible_pour_commande`, args: { customer: client } })).message || {};
          montrer = !!s.visible || flt(s.utilise) > 0 || flt(s.libere) > 0;
        }
        if (!montrer || frm.doc.name !== client) return;
        frm.add_custom_button("💼 " + __("Cagnotte Projets"), async () => {
          const module = await import(`/assets/booking_ristourne/js/cagnotte_projets.js?v=${encodeURIComponent(window._version_number || "")}`);
          module.ouvrir(client);
        });
      } catch (erreur) { /* le bouton est un plus : la fiche s'ouvre sans lui */ }
    },
  });
})();
