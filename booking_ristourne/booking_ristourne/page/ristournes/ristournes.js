// Page « Ristournes » (06/12/2026) — booking_ristourne.reglage_ristournes.
// Régler les barèmes par année, voir ce que chaque client gagne, les cagnottes données et ce qui en est utilisé.
// Pas de gabarit .html : une apostrophe droite y casse la page, tout est construit ici.

const RS_API = "booking_ristourne.reglage_ristournes";

frappe.pages["ristournes"].on_page_load = function (wrapper) {
	frappe.ui.make_app_page({ parent: wrapper, title: __("Ristournes"), single_column: true });
	rs_style();
	// AJOUTER, jamais .html() sur .layout-main-section : Frappe y range la barre des filtres.
	const $main = $('<div class="rs-wrap">').appendTo($(wrapper).find(".layout-main-section"));
	wrapper.page.set_secondary_action(__("Recharger"), () => rs_charger($main));
	wrapper.page.add_inner_button(__("Clients B2B"), () => frappe.set_route("clients-b2b"));
	rs_charger($main);
};

const rs_e = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
const rs_n = (v, d) => Number(v || 0).toLocaleString("fr-FR", { minimumFractionDigits: d || 0, maximumFractionDigits: d || 0 });
const rs_dt = (v, d) => `${rs_n(v, d)} DT`;
const rs_pc = (v) => `${Number(v || 0).toLocaleString("fr-FR", { maximumFractionDigits: 2 })} %`;
const rs_jour = (d) => (d ? frappe.datetime.str_to_user(String(d).slice(0, 10)) : "");

const RS_TOUT = "Sur tout le montant", RS_TRANCHES = "Par tranches";
const RS_REGLE = { [RS_TRANCHES]: "Chaque taux ne porte que sur les achats de sa tranche.",
	[RS_TOUT]: "Le taux de la tranche atteinte porte sur tous les achats de l’année." };

/** Le même calcul que le serveur. Par tranches : chaque taux sur sa tranche. Sur tout le montant : le taux de la
 *  tranche atteinte sur tous les achats. */
function rs_calcul(total, paliers, mode) {
	total = Math.max(0, Number(total) || 0);
	let ristourne = 0;
	if (mode === RS_TOUT) {
		let atteinte = null;
		(paliers || []).forEach((p) => { if (p.min <= total) atteinte = p; });
		ristourne = atteinte ? total * (Number(atteinte.taux) || 0) / 100 : 0;
	} else {
		(paliers || []).forEach((p) => {
			const haut = p.max == null ? total : Math.min(total, p.max);
			if (haut > p.min) ristourne += (haut - p.min) * (Number(p.taux) || 0) / 100;
		});
	}
	return { ristourne, effectif: total ? ristourne / total * 100 : 0 };
}

function rs_style() {
	if (document.getElementById("rs-style")) return;
	$(`<style id="rs-style">
		.rs-wrap { max-width: 1120px; margin: 0 auto; padding-bottom: 40px; }
		.rs-intro { color: var(--text-muted); font-size: 13.5px; margin: 6px 0 10px; line-height: 1.5; }
		.rs-annees { display: flex; gap: 8px; margin: 10px 0; flex-wrap: wrap; }
		.rs-annee { border: 1px solid var(--border-color, #e5e7eb); background: var(--card-bg, #fff); border-radius: 999px; padding: 6px 16px; font-weight: 700; cursor: pointer; }
		.rs-annee.on { background: #0f766e; border-color: #0f766e; color: #fff; }
		.rs-alerte { background: #fef3c7; border: 1px solid #f59e0b; color: #78350f; border-radius: 12px; padding: 12px 14px; margin: 12px 0; font-size: 14px; display: flex; gap: 12px; align-items: center; justify-content: space-between; flex-wrap: wrap; }
		.rs-tuiles { display: grid; grid-template-columns: repeat(5, 1fr); gap: 10px; margin: 12px 0; }
		.rs-tuile { background: var(--card-bg, #fff); border: 1px solid var(--border-color, #e5e7eb); border-radius: 12px; padding: 12px 14px; }
		.rs-tuile .t { font-size: 12.5px; color: var(--text-muted); } .rs-tuile .v { font-size: 21px; font-weight: 800; line-height: 1.25; } .rs-tuile .s { font-size: 12px; color: var(--text-muted); }
		.rs-bloc { background: var(--card-bg, #fff); border: 1px solid var(--border-color, #e5e7eb); border-radius: 12px; padding: 16px 18px; margin: 14px 0; }
		.rs-bloc h3 { font-size: 16px; font-weight: 700; margin: 0 0 4px; }
		.rs-sous { color: var(--text-muted); font-size: 13px; margin-bottom: 12px; }
		.rs-baremes { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; }
		.rs-bareme { border: 1px solid var(--border-color, #e5e7eb); border-radius: 10px; padding: 12px; }
		.rs-bareme h4 { font-size: 15px; font-weight: 700; margin: 0 0 2px; display: flex; justify-content: space-between; align-items: center; gap: 8px; }
		.rs-bareme .qui { font-size: 12.5px; color: var(--text-muted); margin-bottom: 8px; }
		.rs-table { width: 100%; border-collapse: collapse; font-size: 13.5px; }
		.rs-table th { text-align: right; font-weight: 600; color: var(--text-muted); padding: 6px 8px; border-bottom: 1px solid var(--border-color, #e5e7eb); }
		.rs-table th:first-child, .rs-table td:first-child { text-align: left; }
		.rs-table td:not(:first-child):not(:last-child) { white-space: nowrap; }   /* un montant ne se coupe pas en deux lignes */
		.rs-table td { text-align: right; padding: 7px 8px; border-bottom: 1px solid var(--border-color, #f1f5f9); }
		.rs-table tr.zero td { color: var(--text-muted); }
		.rs-table tfoot tr.rs-total td { font-weight: 700; border-top: 2px solid var(--border-color, #cbd5e1); border-bottom: 0; background: var(--bg-light-gray, #f8fafc); }
		.rs-accorde { font-size: 13px; margin-bottom: 6px; } .rs-mode { margin-bottom: 6px; }
		.rs-table tr.clic { cursor: pointer; } .rs-table tr.detail td { background: var(--bg-light-gray, #f8fafc); text-align: left; font-size: 13px; }
		.rs-simu { margin-top: 10px; padding-top: 10px; border-top: 1px dashed var(--border-color, #e5e7eb); font-size: 13px; }
		.rs-simu input, .rs-edit input { width: 96px; padding: 4px 6px; border: 1px solid var(--border-color, #d1d5db); border-radius: 6px; text-align: right; background: var(--control-bg, #fff); }
		.rs-simu b { font-size: 14px; }
		.rs-edit td { padding: 4px 6px; } .rs-edit input.taux { width: 62px; }
		.rs-actions { display: flex; gap: 8px; margin-top: 10px; flex-wrap: wrap; }
		.rs-pastille { display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 12px; font-weight: 700; background: #dcfce7; color: #14532d; }
		.rs-pastille.gris { background: #f1f5f9; color: #475569; } .rs-pastille.orange { background: #ffedd5; color: #7c2d12; }
		.rs-vide { color: var(--text-muted); font-size: 13.5px; padding: 6px 0; }
		.rs-msg { white-space: pre-wrap; background: var(--bg-light-gray, #f8fafc); border: 1px solid var(--border-color, #e5e7eb); border-radius: 10px; padding: 9px 11px; font-size: 13px; line-height: 1.45; margin: 8px 0 4px; word-break: break-word; }
		.rs-cout { font-size: 12px; color: var(--text-muted); } .rs-cout.cher { color: #b45309; }
		.rs-canaux { display: flex; gap: 6px; flex-wrap: wrap; margin: 6px 0; font-size: 13px; align-items: center; }
		.rs-message { margin-left: 6px; text-decoration: none; opacity: .75; } .rs-message:hover { opacity: 1; }
		.rs-balises code { cursor: pointer; margin: 0 4px 4px 0; display: inline-block; }
		@media (max-width: 900px) { .rs-tuiles { grid-template-columns: repeat(2, 1fr); } .rs-baremes { grid-template-columns: 1fr; } }
	</style>`).appendTo(document.head);
}

function rs_charger($main, annee) {
	annee = annee || $main.data("annee") || null;
	if (!$main.data("charge")) $main.html('<div class="rs-vide">Chargement…</div>');
	frappe.call({ method: RS_API + ".etat", args: { annee } }).then((r) => {
		const e = r.message || {};
		$main.data("charge", 1).data("annee", e.annee).data("etat", e);
		rs_afficher($main, e);
	});
}

/** Le chiffre d’affaires de déclenchement d’un barème : la fin de sa première tranche quand elle est à 0 %.
 *  En dessous, pas de ristourne. 0 = le barème joue dès le premier dinar. (Rien de plus n’est enregistré : c’est
 *  cette première tranche à 0 %, montrée pour ce qu’elle est.) */
const rs_declenchement = (paliers) => (paliers.length > 1 && !Number(paliers[0].taux) ? Number(paliers[0].max) || 0 : 0);
const rs_apres_declenchement = (paliers) => (rs_declenchement(paliers) > 0 ? paliers.slice(1) : paliers);
const rs_phrase_declenchement = (paliers) => (rs_declenchement(paliers) > 0
	? `Chiffre d’affaires de déclenchement : <b>${rs_dt(rs_declenchement(paliers))}</b> HT <span class="text-muted">— en dessous, pas de ristourne</span>`
	: `Chiffre d’affaires de déclenchement : <b>aucun</b> <span class="text-muted">— la ristourne joue dès le premier dinar</span>`);

function rs_tranche(p) {
	return p.max == null ? `Au-delà de ${rs_n(p.min)} DT` : `De ${rs_n(p.min)} à ${rs_n(p.max)} DT`;
}

function rs_carte_bareme(b, e) {
	return `<div class="rs-bareme" data-bareme="${rs_e(b.name)}">
		<h4><span>${rs_e(b.nom)}${b.client ? ' <span class="rs-pastille orange">un seul client</span>' : ""}</span>
			${e.peut_regler ? '<button type="button" class="btn btn-default btn-xs rs-modifier">Modifier</button>' : ""}</h4>
		<div class="qui">${b.client ? "" : `${rs_n(b.clients)} client(s) dans ce groupe · `}${rs_n(b.acheteurs)} ont acheté en ${e.annee}, ${rs_n(b.gagnants)} gagnent une ristourne</div>
		<div class="rs-accorde">Ristourne accordée en ${e.annee} : <b>${rs_dt(b.accorde, 3)}</b><span class="text-muted"> sur ${rs_dt(b.achats)} d’achats${b.achats ? ` (${rs_pc(b.accorde / b.achats * 100)})` : ""}</span></div>
		<div class="rs-mode"><span class="rs-pastille ${b.mode === RS_TOUT ? "orange" : "gris"}">${b.mode === RS_TOUT ? "Taux sur tout le montant" : "Par tranches"}</span></div>
		<div class="rs-corps">${rs_tableau_paliers(b.paliers)}</div>
		<div class="rs-simu">Pour <input type="number" min="0" step="500" class="rs-montant" value="12000"> DT d’achats HT dans l’année :
			<div class="rs-resultat" style="margin-top:6px"></div></div>
	</div>`;
}

function rs_tableau_paliers(paliers) {
	return `<div class="rs-declenche" style="font-size:13px;margin:6px 0 4px">${rs_phrase_declenchement(paliers)}</div>
		<table class="rs-table"><thead><tr><th>Tranche d’achats HT</th><th>Taux</th></tr></thead><tbody>
		${rs_apres_declenchement(paliers).map((p) => `<tr class="${p.taux ? "" : "zero"}"><td>${rs_tranche(p)}</td><td><b>${rs_pc(p.taux)}</b></td></tr>`).join("")}</tbody></table>`;
}

function rs_simuler($carte, paliers, mode) {
	const total = Number($carte.find(".rs-montant").val()) || 0;
	const c = rs_calcul(total, paliers, mode);
	$carte.find(".rs-resultat").html(`<b>${rs_dt(c.ristourne, 3)}</b> de ristourne, soit ${rs_pc(c.effectif)} du total.
		<span class="text-muted">${RS_REGLE[mode === RS_TOUT ? RS_TOUT : RS_TRANCHES]}</span>`);
}

/** Les tranches en saisie : le chiffre d’affaires de déclenchement, puis pour chaque tranche « jusqu’à » et le taux —
 *  la tranche suivante commence où finit la précédente. */
function rs_lire_edition($carte) {
	const declenchement = Math.max(0, Number($carte.find(".rs-declenchement").val()) || 0);
	const paliers = declenchement > 0 ? [{ min: 0, max: declenchement, taux: 0 }] : [];
	let min = declenchement;
	$carte.find(".rs-edit tbody tr").each((i, tr) => {
		const $tr = $(tr), dernier = $tr.is(":last-child");
		const max = dernier ? null : Number($tr.find(".max").val());
		paliers.push({ min, max, taux: Number($tr.find(".taux").val()) || 0 });
		min = max;
	});
	return paliers;
}

function rs_editer($main, $carte, b) {
	let mode = b.mode === RS_TOUT ? RS_TOUT : RS_TRANCHES;
	$carte.data("mode", mode);
	const dessiner = (paliers) => {
		$carte.find(".rs-mode").html(`<label style="font-size:13px;font-weight:600;margin:4px 0">Calcul :
			<select class="rs-choix-mode" style="margin-left:6px;padding:3px 6px;border-radius:6px;border:1px solid var(--border-color,#d1d5db)">
				<option value="${RS_TRANCHES}" ${mode === RS_TRANCHES ? "selected" : ""}>Par tranches (chaque taux sur sa tranche)</option>
				<option value="${RS_TOUT}" ${mode === RS_TOUT ? "selected" : ""}>Sur tout le montant (le taux atteint sur tous les achats)</option>
			</select></label>`);
		const lignes = rs_apres_declenchement(paliers);
		$carte.find(".rs-corps").html(`<label style="font-size:13px;font-weight:600;margin:8px 0 2px;display:block">Chiffre d’affaires de déclenchement :
				<input type="number" class="rs-declenchement" min="0" step="500" value="${rs_declenchement(paliers)}" style="width:110px;margin:0 6px"> DT HT</label>
			<div class="text-muted" style="font-size:12px;margin-bottom:6px">En dessous, pas de ristourne. 0 = dès le premier dinar.</div>
			<table class="rs-table rs-edit"><thead><tr><th>De</th><th>Jusqu’à</th><th>Taux %</th><th></th></tr></thead><tbody>
			${lignes.map((p, i) => `<tr><td>${rs_n(p.min)} DT</td>
				<td>${i === lignes.length - 1 ? "et plus" : `<input type="number" class="max" min="0" step="500" value="${p.max}">`}</td>
				<td><input type="number" class="taux" min="0" max="100" step="0.5" value="${p.taux}"></td>
				<td>${lignes.length > 1 ? `<button type="button" class="btn btn-default btn-xs rs-oter" data-i="${i}" title="Retirer cette tranche">✕</button>` : ""}</td></tr>`).join("")}
			</tbody></table>
			<div class="rs-actions"><button type="button" class="btn btn-default btn-xs rs-ajouter">+ Ajouter une tranche</button></div>
			<div class="rs-actions"><button type="button" class="btn btn-primary btn-sm rs-enregistrer">Enregistrer</button>
				<button type="button" class="btn btn-default btn-sm rs-annuler">Annuler</button>
				<button type="button" class="btn btn-danger btn-sm rs-supprimer" style="margin-left:auto">🗑 Supprimer ce barème</button></div>`);
		rs_simuler($carte, paliers, mode);
	};
	$carte.addClass("edition").find(".rs-modifier").hide();
	dessiner(b.paliers.map((p) => Object.assign({}, p)));
	$carte.off(".rsed")
		.on("input.rsed", ".rs-edit input, .rs-declenchement", () => {
			const p = rs_lire_edition($carte), sans = p.length - $carte.find(".rs-edit tbody tr").length;   // 1 s'il y a un déclenchement
			$carte.find(".rs-edit tbody tr").each((i, tr) => $(tr).find("td:first").text(`${rs_n(p[i + sans].min)} DT`));
			rs_simuler($carte, p, mode);
		})
		.on("change.rsed", ".rs-choix-mode", (ev) => {
			mode = $(ev.currentTarget).val(); $carte.data("mode", mode);
			rs_simuler($carte, rs_lire_edition($carte), mode);
		})
		.on("click.rsed", ".rs-ajouter", () => {
			const p = rs_lire_edition($carte), d = p[p.length - 1];
			d.max = (d.min || 0) + 10000;
			p.push({ min: d.max, max: null, taux: d.taux });
			dessiner(p);
		})
		.on("click.rsed", ".rs-oter", (ev) => {
			const p = rs_lire_edition($carte), sans = p.length - $carte.find(".rs-edit tbody tr").length;
			p.splice(cint($(ev.currentTarget).data("i")) + sans, 1);
			let min = 0; p.forEach((x, i) => { x.min = min; if (i === p.length - 1) x.max = null; min = x.max; });
			dessiner(p);
		})
		.on("click.rsed", ".rs-annuler", () => rs_charger($main))
		.on("click.rsed", ".rs-supprimer", () => {
			const perdu = b.accorde > 0 ? `<br>Il accorde aujourd’hui <b>${rs_dt(b.accorde, 3)}</b> à ${rs_n(b.gagnants)} client(s) : ce montant ne sera plus gagné.` : "";
			const suite = b.client ? "Ce client suivra de nouveau le barème de son groupe, s’il y en a un."
				: "Les clients de ce groupe ne gagneront plus de ristourne sur cette période, sauf ceux qui ont un barème à eux.";
			frappe.confirm(`Supprimer le barème <b>${rs_e(b.nom)}</b> (du ${rs_jour(b.de)} au ${rs_jour(b.a)}) ?${perdu}<br>${suite}
				<br>Les cagnottes déjà créées ne changent pas. Le barème supprimé reste dans l’historique.`, () => {
				frappe.call({ method: RS_API + ".supprimer", type: "POST", args: { bareme: b.name }, freeze: true })
					.then(() => { frappe.show_alert({ message: "Barème supprimé.", indicator: "green" }); rs_charger($main); });
			});
		})
		.on("click.rsed", ".rs-enregistrer", () => {
			const paliers = rs_lire_edition($carte);
			frappe.confirm(`Changer le barème <b>${rs_e(b.nom)}</b> ?<br>Tout ce que ses clients ont gagné sur la période
				(du ${rs_jour(b.de)} au ${rs_jour(b.a)}) sera recalculé avec ces tranches. L’ancien barème est gardé dans l’historique.`, () => {
				frappe.call({ method: RS_API + ".enregistrer", type: "POST", args: { bareme: b.name, paliers: JSON.stringify(paliers), mode }, freeze: true })
					.then((r) => {
						frappe.show_alert({ message: (r.message || {}).change ? "Barème enregistré." : "Rien n’a changé.", indicator: "green" });
						rs_charger($main);
					});
			});
		});
}

function rs_nouveau($main, e) {
	const d = new frappe.ui.Dialog({
		title: `Ajouter un barème pour ${e.annee}`,
		fields: [
			{ fieldname: "pour", fieldtype: "Select", label: "Pour", options: "Un seul client\nUn groupe de clients", default: "Un seul client", reqd: 1 },
			{ fieldname: "client", fieldtype: "Link", options: "Customer", label: "Client", depends_on: "eval:doc.pour=='Un seul client'",
				description: "Son barème passe avant celui de son groupe." },
			{ fieldname: "groupe", fieldtype: "Link", options: "Customer Group", label: "Groupe", depends_on: "eval:doc.pour=='Un groupe de clients'",
				description: e.groupes_sans_bareme.length ? `Sans barème en ${e.annee} : ${e.groupes_sans_bareme.join(", ")}` : "" },
			{ fieldname: "mode", fieldtype: "Select", label: "Calcul", options: `${RS_TOUT}\n${RS_TRANCHES}`, default: RS_TOUT, reqd: 1,
				description: "Sur tout le montant : le taux de la tranche atteinte porte sur tous ses achats de l’année. Par tranches : chaque taux ne porte que sur les achats de sa tranche." },
			{ fieldtype: "HTML", fieldname: "tranches" },
			{ fieldtype: "HTML", fieldname: "exemple" },
		],
		primary_action_label: "Créer",
		primary_action: (v) => {
			const groupe = v.pour === "Un groupe de clients" ? v.groupe : null, client = v.pour === "Un seul client" ? v.client : null;
			if (!groupe && !client) { frappe.msgprint("Choisissez un client ou un groupe."); return; }
			const l = lire();
			if (!l.some((x) => x.taux > 0)) { frappe.msgprint("Indiquez au moins un taux de ristourne."); return; }
			if (l.some((x) => x.taux > 100)) { frappe.msgprint("Un taux ne peut pas dépasser 100 %."); return; }
			if (new Set(l.map((x) => x.seuil)).size < l.length) { frappe.msgprint("Deux tranches commencent au même montant."); return; }
			frappe.call({ method: RS_API + ".creer", type: "POST", freeze: true,
				args: { annee: e.annee, groupe, client, mode: v.mode, paliers: JSON.stringify(paliers()) } })
				.then(() => { d.hide(); frappe.show_alert({ message: "Barème créé.", indicator: "green" }); rs_charger($main); });
		},
	});
	// Les tranches : une ligne « À partir de … DT → … % » par taux, autant qu'on veut (« + Ajouter une tranche »).
	const $t = d.fields_dict.tranches.$wrapper;
	const ligne = (seuil, premiere) => `<div class="rs-nt" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:6px">
		<span${premiere ? ' style="font-weight:600;flex-basis:100%"' : ""}>${premiere ? "Chiffre d’affaires de déclenchement (achats HT dans l’année)" : "À partir de"}</span>
		<input type="number" min="0" step="any" class="form-control rs-nt-seuil" style="width:130px" value="${seuil}">
		<span>DT →</span><input type="number" min="0" max="100" step="any" class="form-control rs-nt-taux" style="width:90px" placeholder="taux">
		<span>%</span>${premiere ? "" : '<button type="button" class="btn btn-xs btn-default rs-nt-retirer" title="Retirer cette tranche">✕</button>'}</div>`;
	$t.html(`<div class="rs-nt-lignes">${ligne(0, true)}</div>
		<div class="text-muted" style="font-size:12px;margin:0 0 8px">En dessous de ce chiffre d’affaires, pas de ristourne. 0 = dès le premier dinar.</div>
		<button type="button" class="btn btn-xs btn-default rs-nt-ajouter">+ Ajouter une tranche (un taux plus haut à partir d’un autre montant)</button>
		<div style="margin-bottom:10px"></div>`);
	/** Les lignes remplies (une ligne sans taux est ignorée), de la plus petite à la plus grande. */
	const lire = () => $t.find(".rs-nt").map((_, el) => ({ seuil: Math.max(0, Number($(el).find(".rs-nt-seuil").val()) || 0),
		taux: Number($(el).find(".rs-nt-taux").val()) || 0, vide: $(el).find(".rs-nt-taux").val() === "" })).get()
		.filter((x) => !x.vide).sort((a, b) => a.seuil - b.seuil);
	const paliers = () => {
		const l = lire();
		const p = l.map((x, i) => ({ min: x.seuil, max: i + 1 < l.length ? l[i + 1].seuil : null, taux: x.taux }));
		if (!l.length) return [{ min: 0, max: null, taux: 0 }];
		if (l[0].seuil > 0) p.unshift({ min: 0, max: l[0].seuil, taux: 0 });      // sous la première tranche : rien
		return p;
	};
	const exemple = () => {
		const seuils = lire().map((x) => x.seuil).filter((x) => x > 0), mode = d.get_value("mode");
		const montants = seuils.length ? [...new Set([seuils[0] * 0.8, ...seuils, seuils[seuils.length - 1] * 1.5])].slice(0, 7) : [5000, 20000];
		d.fields_dict.exemple.$wrapper.html(`<div class="text-muted" style="font-size:13px"><b>Ce que cela donne :</b><br>
			${montants.map((m) => `${rs_dt(m)} d’achats → <b>${rs_dt(rs_calcul(m, paliers(), mode).ristourne, 3)}</b>`).join("<br>")}</div>`);
	};
	$t.on("input", "input", exemple)
		.on("click", ".rs-nt-ajouter", () => { $(ligne("")).appendTo($t.find(".rs-nt-lignes")).find(".rs-nt-seuil").focus(); })
		.on("click", ".rs-nt-retirer", (ev) => { $(ev.currentTarget).closest(".rs-nt").remove(); exemple(); });
	d.fields_dict.mode.df.onchange = exemple;
	d.show();
	exemple();
}

/** Lier un compte à un compte principal : achats additionnés, cagnotte commune (booking_ristourne.comptes_lies). */
function rs_lier($main) {
	const d = new frappe.ui.Dialog({
		title: "Lier des comptes pour la ristourne",
		fields: [
			{ fieldname: "principal", fieldtype: "Link", options: "Customer", label: "Compte principal", reqd: 1,
				description: "Celui qui porte le barème et la cagnotte." },
			{ fieldname: "compte", fieldtype: "Link", options: "Customer", label: "Compte à compter avec lui", reqd: 1,
				description: "Ses achats s’ajoutent à ceux du compte principal. Pour un troisième compte, recommencez avec le même compte principal." },
			{ fieldtype: "HTML", options: `<div class="text-muted" style="font-size:13px">Dès la liaison, les achats de l’année en cours des deux comptes sont additionnés,
				et leurs cagnottes de l’année ne font plus qu’une.</div>` },
		],
		primary_action_label: "Lier",
		primary_action: (v) => {
			frappe.call({ method: RS_API + ".lier", type: "POST", args: { principal: v.principal, compte: v.compte }, freeze: true })
				.then(() => { d.hide(); frappe.show_alert({ message: "Comptes liés.", indicator: "green" }); rs_charger($main); });
		},
	});
	d.show();
}

/* ── Messages aux clients (SMS / e-mail) — booking_ristourne.messages_ristourne ────────────────────────────────── */

const RS_GSM = "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà^{}\\[~]|€";

/** Le même compte que le serveur : un caractère hors alphabet SMS (émoji, ’, ê…) fait compter par 67 au lieu de 153. */
function rs_analyser(texte) {
	const lettres = Array.from(texte || ""), hors = [...new Set(lettres.filter((c) => !RS_GSM.includes(c)))].sort();
	const n = (texte || "").length;
	const sms = !n ? 0 : hors.length ? (n <= 70 ? 1 : Math.ceil(n / 67)) : (n <= 160 ? 1 : Math.ceil(n / 153));
	return { caracteres: n, sms, hors_gsm: hors.join("") };
}

function rs_cout(a) {
	a = a || {};
	return `<span class="rs-cout ${a.hors_gsm ? "cher" : ""}">${rs_n(a.caracteres)} caractères = <b>${rs_n(a.sms)} SMS</b> par numéro${a.hors_gsm
		? ` — ces caractères coûtent plus cher par SMS : ${rs_e(Array.from(a.hors_gsm).join(" "))}` : ""}</span>`;
}

const rs_oui_non = (oui) => `<span class="rs-pastille ${oui ? "" : "gris"}">${oui ? "Oui" : "Non"}</span>`;

function rs_bloc_messages(e) {
	const m = e.messages;
	if (!m) return "";
	const a = m.annuel, s = m.situation, p = m.palier, passee = e.annee < e.cette_annee;
	const regler = (quoi, libelle) => (e.peut_regler ? `<div class="rs-actions"><button type="button" class="btn btn-default btn-xs rs-regler-message" data-quoi="${quoi}">${libelle}</button></div>` : "");
	return `<div class="rs-bloc rs-messages"><h3>Messages aux clients (SMS / e-mail)</h3>
		<div class="rs-sous">Ce que les clients reçoivent au sujet de leur ristourne, et quand.${m.simulation
			? ' <span class="rs-pastille orange">Copie de test : rien ne part vraiment, les envois sont simulés</span>' : ""}</div>
		<div class="rs-baremes">
			<div class="rs-bareme"><h4><span>1er janvier : annonce de la cagnotte</span><span class="rs-pastille">Automatique</span></h4>
				<div class="qui">Le 1er janvier ${a.annee_envoi}, chaque client qui a gagné une ristourne en ${e.annee} reçoit ce message, quand sa cagnotte est créée.</div>
				<div class="rs-canaux">SMS ${rs_oui_non(a.sms)} E-mail ${rs_oui_non(a.email)}${a.email ? '<span class="text-muted">quand la fiche a une adresse</span>' : ""}</div>
				${passee ? "" : `<div style="font-size:13px">À ce jour : <b>${rs_n(a.gagnants)} client(s)</b>, ${rs_dt(a.montant, 3)} —
					${rs_n(a.avec_numero)} ont un numéro, ${rs_n(a.avec_email)} ont un e-mail.</div>`}
				<div class="rs-msg">${rs_e(a.exemple)}</div>${rs_cout(a.analyse)}
				${regler("annuel", "Régler")}
			</div>
			<div class="rs-bareme"><h4><span>Sa situation à ce jour</span><span class="rs-pastille gris">À la demande</span></h4>
				<div class="qui">Où en est le client : ses achats, sa ristourne gagnée, ce qui lui manque pour le taux suivant, ce qui est disponible.
					Jamais envoyé tout seul : cliquez sur <b>✉</b> à côté d’un client dans le tableau des gains, relisez, envoyez.</div>
				<div class="rs-msg">${rs_e(s.exemple)}</div>${rs_cout(s.analyse)}
				${regler("situation", "Régler le texte")}
			</div>
			${p ? `<div class="rs-bareme"><h4><span>Palier presque atteint</span><span class="rs-pastille ${p.actif ? "" : "gris"}">${p.actif ? "Automatique" : "Éteint"}</span></h4>
				<div class="qui">Quand il manque peu au client pour passer au taux suivant (moins de ${rs_n(p.part)} % du seuil), une fois par palier et par année.
					Le chiffre d’affaires de déclenchement compte comme un palier. Il fait partie des relances des pros${(p.groupes || []).length
						? ` (${rs_e(p.groupes.join(", "))}, et tout client qui a un barème à lui)` : ""}.${p.attente ? ` <b>${rs_e(p.attente)}</b>` : ""}</div>
				<div class="rs-canaux">SMS ${rs_oui_non(p.actif)} E-mail ${rs_oui_non(p.actif)}${p.actif ? '<span class="text-muted">quand la fiche a une adresse</span>' : ""}</div>
				<div class="rs-msg">${rs_e(p.texte)}</div>
				${e.peut_regler ? `<div class="rs-actions"><a class="btn btn-default btn-xs" href="/app/clients-b2b">Régler dans Clients B2B</a>
					<a class="btn btn-default btn-xs" href="/app/config-modeles-sms">Modifier le texte</a></div>` : ""}
			</div>` : ""}
		</div></div>`;
}

/** Régler un message : SMS / e-mail (annonce du 1er janvier seulement) et son texte, avec l’aperçu en direct. */
function rs_regler_message($main, e, quoi) {
	const m = e.messages[quoi], annuel = quoi === "annuel";
	const d = new frappe.ui.Dialog({
		title: annuel ? "Annonce du 1er janvier" : "Texte de « Sa situation à ce jour »",
		fields: [
			...(annuel ? [
				{ fieldname: "sms", fieldtype: "Check", label: "Envoyer par SMS", default: m.sms ? 1 : 0,
					description: m.sms_regle ? "" : "Jamais réglé ici : suit pour l’instant la case « Envoyer OTP par SMS » des réglages AquaWorld." },
				{ fieldname: "email", fieldtype: "Check", label: "Envoyer aussi par e-mail", default: m.email ? 1 : 0,
					description: `En plus du SMS, aux clients dont la fiche porte un e-mail (${rs_n(m.avec_email)} sur ${rs_n(m.gagnants)} à ce jour).` },
			] : []),
			{ fieldname: "texte", fieldtype: "Small Text", label: "Texte du message", default: m.texte },
			{ fieldtype: "HTML", fieldname: "aide" },
		],
		primary_action_label: "Enregistrer",
		primary_action: (v) => {
			const valeurs = { [quoi + "_texte"]: v.texte || "" };
			if (annuel && cint(v.sms) !== (m.sms ? 1 : 0)) valeurs.annuel_sms = cint(v.sms);
			if (annuel && cint(v.email) !== (m.email ? 1 : 0)) valeurs.annuel_email = cint(v.email);
			frappe.call({ method: RS_API + ".regler_messages", type: "POST", args: { valeurs }, freeze: true }).then((r) => {
				d.hide();
				frappe.show_alert({ message: ((r.message || {}).change || []).length ? "Réglage enregistré." : "Rien n’a changé.", indicator: "green" });
				rs_charger($main);
			});
		},
	});
	const $aide = d.fields_dict.aide.$wrapper, $texte = d.fields_dict.texte.$input.attr("rows", 7);
	$aide.html(`<div class="rs-balises" style="font-size:12.5px">Mots remplacés à l’envoi (cliquez pour l’ajouter) :<br>
			${m.balises.split(" ").map((b) => `<code>${rs_e(b)}</code>`).join("")}</div>
		<div class="text-muted" style="font-size:12.5px;margin-top:4px">Une ligne dont un mot n’a pas de valeur pour le client n’est pas envoyée.</div>
		<div style="font-size:12.5px;font-weight:600;margin-top:10px">Ce que recevra le client (exemple)</div>
		<div class="rs-msg rs-apercu">${rs_e(m.exemple)}</div><div class="rs-apercu-cout">${rs_cout(m.analyse)}</div>
		<div class="rs-actions"><button type="button" class="btn btn-default btn-xs rs-origine">Revenir au texte d’origine</button></div>`);
	let dernier = 0;
	const apercu = frappe.utils.debounce(() => {
		const moi = ++dernier;
		frappe.call({ method: RS_API + ".apercu_message", type: "POST", args: { quoi, texte: $texte.val(), annee: e.annee } }).then((r) => {
			if (moi !== dernier || !r.message) return;
			$aide.find(".rs-apercu").text(r.message.exemple);
			$aide.find(".rs-apercu-cout").html(rs_cout(r.message.analyse));
		});
	}, 350);
	$texte.on("input", apercu);
	$aide.on("click", ".rs-balises code", (ev) => {
		const el = $texte.get(0), b = $(ev.currentTarget).text(), debut = el.selectionStart == null ? el.value.length : el.selectionStart;
		el.value = el.value.slice(0, debut) + b + el.value.slice(el.selectionEnd == null ? debut : el.selectionEnd);
		d.set_value("texte", el.value); el.focus(); apercu();
	});
	$aide.on("click", ".rs-origine", () => { d.set_value("texte", m.defaut); $texte.val(m.defaut); apercu(); });
	d.show();
}

/** Envoyer à UN client sa situation à ce jour : le message est montré tel qu’il partira, on peut le retoucher. */
function rs_envoyer_situation(client) {
	frappe.call({ method: RS_API + ".situation_client", args: { client }, freeze: true }).then((r) => {
		const s = r.message;
		if (!s) return;
		const d = new frappe.ui.Dialog({
			title: `Message à ${s.nom}`,
			fields: [
				{ fieldtype: "HTML", fieldname: "tete" },
				{ fieldname: "texte", fieldtype: "Small Text", label: "Message (vous pouvez le retoucher)", default: s.texte },
				{ fieldtype: "HTML", fieldname: "cout" },
				{ fieldname: "sms", fieldtype: "Check", label: "Par SMS", default: s.numeros.length && !s.refus_sms ? 1 : 0, read_only: s.numeros.length ? 0 : 1,
					description: s.numeros.length ? `${s.numeros.length} numéro(s) : ${s.numeros.join(", ")}` : "Pas de numéro sur sa fiche (« Liste Telephone »)." },
				{ fieldname: "email", fieldtype: "Check", label: "Par e-mail", default: s.email ? 1 : 0, read_only: s.email ? 0 : 1,       // SMS et e-mail dès que c’est possible
					description: s.email ? s.email : "Pas d’e-mail sur sa fiche." },
			],
			primary_action_label: "Envoyer",
			primary_action: (v) => {
				if (!cint(v.sms) && !cint(v.email)) { frappe.msgprint("Cochez SMS, e-mail, ou les deux."); return; }
				frappe.call({ method: RS_API + ".envoyer_situation", type: "POST", freeze: true,
					args: { client, texte: v.texte || "", sms: cint(v.sms), email: cint(v.email) } }).then((x) => {
					const o = x.message || {};
					d.hide();
					frappe.msgprint({ title: o.parti ? "Message envoyé" : "Message non envoyé", indicator: o.parti ? "green" : "orange", message: rs_e(o.resume || "") });
				});
			},
		});
		d.fields_dict.tete.$wrapper.html(`${s.simulation ? '<div class="rs-alerte" style="margin-top:0">Copie de test : rien ne partira vraiment, l’envoi sera simulé.</div>' : ""}
			${s.refus_sms ? '<div class="rs-alerte" style="margin-top:0">Ce client a dit <b>non aux SMS</b> de relance : la case SMS n’est pas cochée.</div>' : ""}`);
		const $texte = d.fields_dict.texte.$input.attr("rows", 8), $cout = d.fields_dict.cout.$wrapper;
		const compter = () => $cout.html(rs_cout(rs_analyser($texte.val())));
		$texte.on("input", compter);
		$cout.html(rs_cout(s.analyse));                       // à l’ouverture la case n’est pas encore remplie : le compte du serveur
		d.show();
	});
}

function rs_afficher($main, e) {
	const t = e.totaux || {}, suivante = e.annee + 1;
	const part = t.cagnottes ? Math.round(t.utilise / t.cagnottes * 100) : 0;
	const passee = e.annee < e.cette_annee, future = e.annee > e.cette_annee;
	const gagnants = (e.gains || []).filter((g) => g.ristourne > 0);
	// Un client qui a un barème à lui reste toujours visible, même à 0 : on vient de le régler, on veut voir ce qui lui manque.
	const montres = (e.gains || []).filter((g) => g.ristourne > 0 || g.propre), autres = (e.gains || []).filter((g) => !(g.ristourne > 0 || g.propre));
	// Part de la ristourne dans les achats du client : ce que le barème lui rend vraiment (le taux de la tranche
	// atteinte ne porte, par tranches, que sur une partie de ses achats).
	const rs_part = (ristourne, achats) => (achats > 0 ? `${rs_n(ristourne / achats * 100, 2)} %` : "—");
	const achats_gagnants = gagnants.reduce((x, g) => x + (g.achats || 0), 0);
	const ttc_gagnants = gagnants.reduce((x, g) => x + (g.achats_ttc || 0), 0);
	// Comptes liés : la ligne est celle du compte principal, achats et cagnotte de tous ses comptes réunis.
	const rs_lies = (comptes) => ((comptes || []).length
		? ` <span class="rs-pastille" title="${rs_e("Compté avec : " + comptes.join(", "))}">+ ${comptes.length} compte(s) lié(s)</span>` : "");
	const peut_ecrire = e.peut_regler && e.annee === e.cette_annee && e.messages;      // « à ce jour » = l’année en cours
	const ligne_gain = (g) => `<tr class="${g.ristourne > 0 ? "" : "zero"}">
		<td><a href="/app/customer/${encodeURIComponent(g.client)}">${rs_e(g.nom)}</a>${g.propre ? ' <span class="rs-pastille orange">barème à lui</span>' : ""}${rs_lies(g.comptes)}${peut_ecrire
			? `<a href="#" class="rs-message" data-client="${rs_e(g.client)}" title="Lui envoyer sa situation à ce jour (SMS / e-mail)">✉</a>` : ""}</td>
		<td>${rs_e(g.groupe)}</td><td>${rs_dt(g.achats)}</td><td>${rs_dt(g.achats_ttc)}</td><td>${rs_pc(g.taux_tranche)}</td>
		<td><b>${rs_dt(g.ristourne, 3)}</b></td><td>${rs_part(g.ristourne, g.achats)}</td><td>${rs_part(g.ristourne, g.achats_ttc)}</td>
		<td>${g.manque == null ? '<span class="rs-pastille">dernière tranche</span>' : `encore ${rs_dt(g.manque)} → ${rs_pc(g.taux_suivant)}`}</td></tr>`;
	$main.html(`
		<div class="rs-intro">Le client <b>gagne</b> sa ristourne sur ses achats de l’année (bons de livraison validés, hors taxes, retours déduits), selon son barème ou celui de son groupe.
			Le 1er janvier suivant, elle devient sa <b>cagnotte</b> : libérée par douzièmes chaque mois, utilisée en remise sur ses commandes, perdue au 31 décembre.</div>
		<div class="rs-annees">${(e.annees || []).map((a) => `<button type="button" class="rs-annee ${a === e.annee ? "on" : ""}" data-annee="${a}">${a}</button>`).join("")}</div>
		${e.peut_regler && !passee && (e.a_reconduire || []).length ? `<div class="rs-alerte">
			<span><b>Aucun barème pour ${suivante}</b> (${rs_e(e.a_reconduire.join(", "))}). Sans barème, dès le 1er janvier ${suivante}
				la fiche de ces clients n’affichera plus rien à gagner.</span>
			<button type="button" class="btn btn-primary btn-sm rs-reconduire">Reconduire les barèmes de ${e.annee} pour ${suivante}</button></div>` : ""}
		<div class="rs-tuiles">
			<div class="rs-tuile"><div class="t">Achats des clients à barème en ${e.annee}</div><div class="v">${rs_dt(t.achats)}</div><div class="s">${rs_n(t.acheteurs)} client(s)</div></div>
			<div class="rs-tuile"><div class="t">Ristourne gagnée en ${e.annee}</div><div class="v">${rs_dt(t.gagne)}</div><div class="s">${rs_n(t.gagnants)} client(s) · cagnotte de ${suivante}</div></div>
			<div class="rs-tuile"><div class="t">Cagnottes de ${e.annee}</div><div class="v">${rs_dt(t.cagnottes)}</div><div class="s">${rs_n((e.cagnottes || []).length)} client(s) · gagnées en ${e.annee - 1}</div></div>
			<div class="rs-tuile"><div class="t">Utilisé en remise</div><div class="v">${rs_dt(t.utilise)}</div><div class="s">${part} % des cagnottes</div></div>
			<div class="rs-tuile"><div class="t">${passee ? "Perdu au 31 décembre" : "Reste à utiliser avant le 31/12"}</div><div class="v">${rs_dt(t.reste)}</div><div class="s">${passee || future ? "" : `dont ${rs_dt(t.disponible)} disponibles aujourd’hui`}</div></div>
		</div>

		<div class="rs-bloc"><h3>Les barèmes de ${e.annee}</h3>
			<div class="rs-sous">Un barème par groupe de clients, ou pour un seul client (le sien passe avant celui de son groupe). Deux calculs possibles :
				<b>par tranches</b> (chaque taux ne porte que sur les achats de sa tranche) ou <b>sur tout le montant</b> (le taux de la tranche atteinte porte sur tous les achats).</div>
			${(e.baremes || []).length ? `<div class="rs-baremes">${e.baremes.map((b) => rs_carte_bareme(b, e)).join("")}</div>`
				: `<div class="rs-vide">Aucun barème pour ${e.annee}.</div>`}
			<div class="rs-actions" style="align-items:center">
				${e.peut_regler ? '<button type="button" class="btn btn-default btn-sm rs-nouveau">+ Ajouter un barème</button>' : ""}
				${(e.groupes_sans_bareme || []).length ? `<span class="text-muted" style="font-size:13px">Groupes de professionnels sans barème en ${e.annee} : <b>${rs_e(e.groupes_sans_bareme.join(", "))}</b></span>` : ""}
			</div>
		</div>

		<div class="rs-bloc"><h3>Comptes liés</h3>
			<div class="rs-sous">Un client qui achète sous plusieurs comptes (plusieurs entités) : leurs achats sont <b>additionnés</b> pour la ristourne, avec le barème du compte principal,
				et ils partagent <b>une seule cagnotte</b> — chaque remise prise par l’un des comptes la fait baisser pour tous.</div>
			${(e.familles || []).length ? `<table class="rs-table rs-familles"><thead><tr><th>Compte principal</th><th style="text-align:left">Comptes comptés avec lui</th></tr></thead><tbody>
				${e.familles.map((f) => `<tr><td><a href="/app/customer/${encodeURIComponent(f.principal)}">${rs_e(f.nom)}</a></td>
					<td style="text-align:left;white-space:normal">${f.comptes.map((c) => `<span class="rs-pastille" style="margin:0 6px 4px 0"><a href="/app/customer/${encodeURIComponent(c.client)}">${rs_e(c.nom)}</a>${e.peut_regler
						? ` <a href="#" class="rs-delier" data-compte="${rs_e(c.client)}" data-nom="${rs_e(c.nom)}" data-principal="${rs_e(f.nom)}" title="Ne plus compter ce compte avec ${rs_e(f.nom)}">✕</a>` : ""}</span>`).join("")}</td></tr>`).join("")}
				</tbody></table>` : '<div class="rs-vide">Aucun compte lié : chaque client est compté seul.</div>'}
			${e.peut_regler ? '<div class="rs-actions"><button type="button" class="btn btn-default btn-sm rs-lier">+ Lier des comptes</button></div>' : ""}
		</div>

		${rs_bloc_messages(e)}

		<div class="rs-bloc"><h3>Ce que chaque client a gagné en ${e.annee}</h3>
			<div class="rs-sous">${passee ? `Versé en cagnotte le 1er janvier ${suivante}.` : `À ce jour. Ce montant deviendra sa cagnotte le 1er janvier ${suivante}.`}</div>
			${(e.gains || []).length ? `<table class="rs-table"><thead><tr><th>Client</th><th>Groupe</th><th>Achats HT</th><th>Achats TTC</th><th>Tranche atteinte</th><th>Ristourne gagnée</th><th title="Ristourne gagnée ÷ achats HT du client">% du HT</th><th title="Ristourne gagnée ÷ achats TTC du client">% du TTC</th><th>Pour passer au taux suivant</th></tr></thead>
				<tbody>${montres.map(ligne_gain).join("")}</tbody>
				<tbody class="rs-autres-lignes" style="display:none">${autres.map(ligne_gain).join("")}</tbody>
				<tfoot><tr class="rs-total"><td>Total accordé en ${e.annee}</td><td>${rs_n(t.gagnants)} client(s)</td><td>${rs_dt(achats_gagnants)}</td><td>${rs_dt(ttc_gagnants)}</td><td></td>
					<td><b>${rs_dt(t.gagne, 3)}</b></td><td><b>${rs_part(t.gagne, achats_gagnants)}</b></td><td><b>${rs_part(t.gagne, ttc_gagnants)}</b></td>
					<td>${t.achats ? `${rs_part(t.gagne, t.achats)} des ${rs_dt(t.achats)} HT achetés par les ${rs_n(t.acheteurs)} clients à barème` : ""}</td></tr></tfoot></table>
				${autres.length ? `<div class="rs-actions"><button type="button" class="btn btn-default btn-xs rs-voir-autres">Montrer aussi les ${rs_n(autres.length)} client(s) qui n’ont encore rien gagné</button></div>` : ""}`
				: `<div class="rs-vide">Aucun achat de client à barème en ${e.annee}.</div>`}
		</div>

		<div class="rs-bloc"><h3>Les cagnottes de ${e.annee}</h3>
			<div class="rs-sous">Gagnées sur les achats de ${e.annee - 1}. ${passee || future ? "" : `${rs_n(e.mois_liberes)} douzième(s) libéré(s) à ce jour. `}Cliquez sur un client pour voir ses commandes remisées.</div>
			${(e.cagnottes || []).length ? `<table class="rs-table"><thead><tr><th>Client</th><th>Cagnotte de l’année</th><th>Libéré à ce jour</th><th>Utilisé</th><th>Disponible aujourd’hui</th><th>${passee ? "Perdu" : "Non utilisé"}</th></tr></thead><tbody>
				${e.cagnottes.map((c, i) => `<tr class="clic" data-cagnotte="${i}"><td>▸ <a href="/app/customer/${encodeURIComponent(c.client)}" onclick="event.stopPropagation()">${rs_e(c.nom)}</a>${rs_lies(c.comptes)}</td>
					<td><b>${rs_dt(c.annuel, 3)}</b></td><td>${rs_dt(c.libere, 3)}</td><td>${rs_dt(c.utilise, 3)}</td><td>${rs_dt(c.disponible, 3)}</td>
					<td>${c.reste > 0.0005 ? rs_dt(c.reste, 3) : '<span class="rs-pastille">tout utilisé</span>'}</td></tr>
					<tr class="detail" data-detail="${i}" style="display:none"><td colspan="6">${c.utilisations.length
						? c.utilisations.map((u) => `${rs_jour(u.date)} · <a href="/app/sales-order/${encodeURIComponent(u.commande || "")}">${rs_e(u.commande)}</a> · <b>${rs_dt(u.montant, 3)}</b>${u.compte ? ` · ${rs_e(u.compte)}` : ""}`).join("<br>")
						: "Aucune remise prise sur cette cagnotte."}</td></tr>`).join("")}</tbody>
				<tfoot><tr class="rs-total"><td>Total</td><td><b>${rs_dt(t.cagnottes, 3)}</b></td><td>${rs_dt(e.cagnottes.reduce((x, c) => x + c.libere, 0), 3)}</td>
					<td>${rs_dt(t.utilise, 3)}</td><td>${rs_dt(t.disponible, 3)}</td><td>${rs_dt(t.reste, 3)}</td></tr></tfoot></table>`
				: `<div class="rs-vide">Aucune cagnotte en ${e.annee}.${future ? ` Elles seront créées le 1er janvier ${e.annee}, à partir de ce que chacun a gagné en ${e.annee - 1}.` : ""}</div>`}
		</div>`);

	// [data-bareme] : les cartes des messages ont la même allure mais ne sont pas des barèmes.
	$main.find(".rs-bareme[data-bareme]").each((_, el) => {
		const $carte = $(el), b = (e.baremes || []).find((x) => x.name === $carte.data("bareme"));
		rs_simuler($carte, b.paliers, b.mode);
		$carte.on("input", ".rs-montant", () => $carte.hasClass("edition")
			? rs_simuler($carte, rs_lire_edition($carte), $carte.data("mode")) : rs_simuler($carte, b.paliers, b.mode));
		$carte.on("click", ".rs-modifier", () => rs_editer($main, $carte, b));
	});
	$main.off(".rs")
		.on("click.rs", ".rs-annee", (ev) => rs_charger($main, cint($(ev.currentTarget).data("annee"))))
		.on("click.rs", ".rs-nouveau", () => rs_nouveau($main, e))
		.on("click.rs", ".rs-lier", () => rs_lier($main))
		.on("click.rs", ".rs-regler-message", (ev) => rs_regler_message($main, e, $(ev.currentTarget).data("quoi")))
		.on("click.rs", ".rs-message", (ev) => { ev.preventDefault(); rs_envoyer_situation($(ev.currentTarget).data("client")); })
		.on("click.rs", ".rs-delier", (ev) => {
			ev.preventDefault();
			const d = $(ev.currentTarget).data();
			frappe.confirm(`Ne plus compter <b>${rs_e(d.nom)}</b> avec <b>${rs_e(d.principal)}</b> ?<br>Ses achats sortent du calcul commun : chacun est de nouveau compté seul.
				La cagnotte déjà créée reste sur le compte principal.`, () => {
				frappe.call({ method: RS_API + ".delier", type: "POST", args: { compte: d.compte }, freeze: true })
					.then(() => { frappe.show_alert({ message: "Liaison retirée.", indicator: "green" }); rs_charger($main); });
			});
		})
		.on("click.rs", ".rs-voir-autres", (ev) => { $main.find(".rs-autres-lignes").show(); $(ev.currentTarget).closest(".rs-actions").remove(); })
		.on("click.rs", "tr[data-cagnotte]", (ev) => $main.find(`tr[data-detail="${$(ev.currentTarget).data("cagnotte")}"]`).toggle())
		.on("click.rs", ".rs-reconduire", () => {
			frappe.confirm(`Créer pour <b>${suivante}</b> les mêmes barèmes qu’en ${e.annee} ?<br>Vous pourrez ensuite changer leurs tranches.`, () => {
				frappe.call({ method: RS_API + ".reconduire", type: "POST", args: { annee: e.annee }, freeze: true }).then((r) => {
					frappe.show_alert({ message: `${((r.message || {}).crees || []).length} barème(s) créé(s) pour ${suivante}.`, indicator: "green" });
					rs_charger($main, suivante);
				});
			});
		});
}
