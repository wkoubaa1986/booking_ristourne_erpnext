// Cagnotte « Projets » — le relevé d'un client pro, pour les employés (20/12/2026).
// Ce qu'on lui a donné (de quelle commande, pour quel client final, où ça en est) et où il l'a utilisé.
// Module chargé à la demande depuis la commande et la fiche du client : `ouvrir(client)`.

const API = "booking_ristourne.projets";
const e = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
const dt = (v) => `<span dir="ltr">${Number(v || 0).toLocaleString("fr-FR", { minimumFractionDigits: 3, maximumFractionDigits: 3 })} DT</span>`;
const jour = (d) => (d ? frappe.datetime.str_to_user(String(d).slice(0, 10)) : "");
const lien = (commande) => (commande ? `<a href="/app/sales-order/${encodeURIComponent(commande)}" target="_blank">${e(commande)}</a>` : "—");

const ETATS = { "Disponible": ["#2e7d32", "Versé dans la cagnotte"], "En attente": ["#b26a00", "En attente"], "Annulé": ["#8a8a8a", "Annulé"] };
const MOTIFS = { service: "main d’œuvre ou service : rien", sans_prix_pro: "pas de prix dans sa liste : rien",
	sans_remise: "vendu à son prix ou en dessous : rien", plafonne: "plafonné à sa remise" };

function style() {
	if (document.getElementById("cp-style")) return;
	$(`<style id="cp-style">
		.cp-cartes { display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 14px; }
		.cp-carte { flex: 1 1 150px; border: 1px solid var(--border-color); border-radius: 8px; padding: 10px 12px; background: var(--fg-color); }
		.cp-carte span { display: block; font-size: 12px; color: var(--text-muted); }
		.cp-carte b { font-size: 18px; }
		.cp-carte.cp-fort { border-left: 4px solid #2e7d32; }
		.cp-carte.cp-alerte { border-left: 4px solid #b71c1c; }
		.cp-titre { font-weight: 600; margin: 16px 0 6px; }
		.cp-table { width: 100%; border-collapse: collapse; font-size: 13px; }
		.cp-table th, .cp-table td { padding: 6px 8px; border-bottom: 1px solid var(--border-color); text-align: left; vertical-align: top; }
		.cp-table td.cp-n, .cp-table th.cp-n { text-align: right; white-space: nowrap; }
		.cp-etat { display: inline-block; padding: 1px 8px; border-radius: 10px; color: #fff; font-size: 12px; white-space: nowrap; }
		.cp-motif { color: var(--text-muted); font-size: 12px; }
		.cp-detail { margin: 4px 0 2px; }
		.cp-detail summary { cursor: pointer; color: var(--text-muted); font-size: 12px; }
		.cp-vide { color: var(--text-muted); padding: 8px 0; }
		.cp-regle { color: var(--text-muted); font-size: 12.5px; margin-bottom: 12px; line-height: 1.5; }
	</style>`).appendTo(document.head);
}

function detail(p) {
	const lignes = (p.detail || []).filter((l) => l && l.article);
	if (!lignes.length) return "";
	return `<details class="cp-detail"><summary>Détail par article</summary><table class="cp-table">
		<tr><th>Article</th><th class="cp-n">Qté</th><th class="cp-n">HT vendu</th><th class="cp-n">À son prix (HT)</th><th class="cp-n">Gagné</th><th></th></tr>
		${lignes.map((l) => `<tr><td>${e(l.article)}<div class="cp-motif">${e(l.nom || "")}</div></td>
			<td class="cp-n">${e(Number(l.qte || 0))}</td><td class="cp-n">${dt(l.ht)}</td>
			<td class="cp-n">${l.prix_pro_ht == null ? "—" : dt(l.prix_pro_ht)}</td><td class="cp-n"><b>${dt(l.commission)}</b></td>
			<td class="cp-motif">${e(MOTIFS[l.motif] || "")}</td></tr>`).join("")}
	</table></details>`;
}

function html(r) {
	const s = r.solde || {};
	const donnes = r.donnes || [], utilises = r.utilises || [];
	const carte = (libelle, valeur, classe) => `<div class="cp-carte ${classe || ""}"><span>${libelle}</span><b>${dt(valeur)}</b></div>`;
	return `
		<div class="cp-regle">Quand ce client nous apporte un client final (« Apporté par » sur la commande), il gagne
			${e(Number((r.regle || {}).taux || 0))} % du hors taxe vendu, plafonné article par article à la remise de sa liste de prix.
			Le montant est versé ici quand la commande est livrée et payée ; il s’utilise en remise sur ses commandes, en plus de la ristourne.</div>
		<div class="cp-cartes">
			${carte("Disponible", s.disponible, "cp-fort")}
			${carte("En attente (pas encore livré ou payé)", s.en_attente)}
			${carte("Déjà utilisé", s.utilise)}
			${carte("Total versé", s.libere)}
			${Number(s.a_regulariser) > 0 ? carte("À régulariser (utilisé au-delà du gagné)", s.a_regulariser, "cp-alerte") : ""}
		</div>
		<div class="cp-titre">Ce qu’on lui a donné — ${donnes.length} projet(s)</div>
		${donnes.length ? `<table class="cp-table">
			<tr><th>Date</th><th>Commande du client final</th><th>Client final</th><th class="cp-n">HT livré</th><th class="cp-n">Gagné</th><th>État</th></tr>
			${donnes.map((p) => {
				const etat = ETATS[p.statut] || ["#666", p.statut];
				const gagne = p.statut === "En attente" && !Number(p.montant) ? `${dt(p.prevu)}<div class="cp-motif">prévu</div>` : dt(p.montant);
				return `<tr><td>${e(jour(p.date))}</td><td>${lien(p.commande)}</td><td>${e(p.client)}</td>
					<td class="cp-n">${dt(p.ht)}</td><td class="cp-n"><b>${gagne}</b><div class="cp-motif">${e(Number(p.taux))} %</div></td>
					<td><span class="cp-etat" style="background:${etat[0]}">${e(etat[1])}</span>
						<div class="cp-motif">${e(p.statut === "Disponible" ? (p.libere_le ? "le " + jour(p.libere_le) : "") : p.motif)}</div></td></tr>
					${p.detail && p.detail.length ? `<tr><td colspan="6" style="border-bottom:1px solid var(--border-color);padding-top:0">${detail(p)}</td></tr>` : ""}`;
			}).join("")}
		</table>` : `<div class="cp-vide">Aucun projet apporté pour l’instant.</div>`}
		<div class="cp-titre">Où il l’a utilisé — ${utilises.length} commande(s)</div>
		${utilises.length ? `<table class="cp-table">
			<tr><th>Date</th><th>Sa commande</th><th class="cp-n">Remise prise sur la cagnotte</th></tr>
			${utilises.map((u) => `<tr><td>${e(jour(u.date))}</td><td>${lien(u.commande)}</td><td class="cp-n"><b>${dt(u.montant)}</b></td></tr>`).join("")}
		</table>` : `<div class="cp-vide">La cagnotte n’a encore servi sur aucune commande.</div>`}`;
}

export async function ouvrir(client) {
	if (!client) return;
	style();
	const d = new frappe.ui.Dialog({ title: __("Cagnotte Projets"), size: "extra-large", fields: [{ fieldtype: "HTML", fieldname: "corps" }] });
	const $corps = d.get_field("corps").$wrapper;
	async function charger() {
		$corps.html(`<div class="cp-vide">Chargement…</div>`);
		try {
			const r = (await frappe.call({ method: `${API}.releve`, args: { customer: client } })).message || {};
			d.set_title(`${__("Cagnotte Projets")} — ${(r.client || {}).nom || client}`);
			$corps.html(html(r));
			if (r.direction && Number((r.solde || {}).en_attente) > 0) {
				d.set_secondary_action_label(__("Vérifier maintenant ce qui est livré et payé"));
				d.set_secondary_action(async () => {
					const v = (await frappe.call({ method: `${API}.verifier_maintenant`, args: { customer: client }, freeze: true })).message || {};
					frappe.show_alert({ message: (v.liberes || []).length ? `${v.liberes.length} projet(s) versé(s) dans la cagnotte` : "Rien de nouveau : encore en attente", indicator: (v.liberes || []).length ? "green" : "orange" });
					charger();
				});
			}
		} catch (erreur) {
			$corps.html(`<div class="cp-vide">Le relevé n’a pas pu être lu. Fermez et rouvrez.</div>`);
		}
	}
	d.show();
	charger();
}
