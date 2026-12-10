frappe.pages["ristournes"].on_page_load = function (wrapper) {
	frappe.ui.make_app_page({ parent: wrapper, title: __("Ristournes"), single_column: true });
	const $main = $('<div class="rs-wrap">').appendTo($(wrapper).find(".layout-main-section"));
	async function recharger() {
		try {
			const vue = await import(`/assets/booking_ristourne/js/vue_ristournes.js?v=${encodeURIComponent(window._version_number || "")}`);
			await vue.rs_charger($main);
		} catch (erreur) {
			$main.text("Impossible d’ouvrir les ristournes. Cliquez sur Recharger pour réessayer.");
		}
	}
	wrapper.page.set_secondary_action(__("Recharger"), recharger);
	wrapper.page.add_inner_button(__("Clients B2B"), () => frappe.set_route("clients-b2b"));
	recharger();
};
