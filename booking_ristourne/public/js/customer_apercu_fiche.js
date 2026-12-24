// booking_ristourne — fiche d'un client : bouton « Voir comme le client » (24/12/2026).
// Ouvre /fiche_client telle que CE client la voit, dans un nouvel onglet, sans code SMS : le serveur
// (booking_ristourne.apercu_fiche.ouvrir) vérifie que l'employé peut lire cette fiche, puis redirige avec un
// jeton d'aperçu d'une heure qui ne vaut que pour son compte. L'aperçu n'est pas compté comme une visite du client.
// Un lien direct, pas un appel suivi d'un window.open : après une attente, le téléphone bloque le nouvel onglet.
// ⚠️ doctype_js : `bench --site <site> clear-cache` après toute évolution.
frappe.ui.form.on("Customer", {
  refresh(frm) {
    if (frm.is_new()) return;
    frm.add_custom_button("👁 " + __("Voir comme le client"), () => {
      window.open("/api/method/booking_ristourne.apercu_fiche.ouvrir?customer=" + encodeURIComponent(frm.doc.name), "_blank");
    });
  },
});
