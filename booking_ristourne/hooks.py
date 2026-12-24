app_name = "booking_ristourne"
app_title = "Booking Ristourne"
app_publisher = "Wassim Koubaa"
app_description = "Application to calculate Cash back and booking for erpnext"
app_email = "koubaawassim@gmail.com"
app_license = "mit"

# Apps
# ------------------

# required_apps = []

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "booking_ristourne",
# 		"logo": "/assets/booking_ristourne/logo.png",
# 		"title": "Booking Ristourne",
# 		"route": "/booking_ristourne",
# 		"has_permission": "booking_ristourne.api.permission.has_app_permission"
# 	}
# ]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/booking_ristourne/css/booking_ristourne.css"
# app_include_js = "/assets/booking_ristourne/js/booking_ristourne.js"

# include js, css files in header of web template
# web_include_css = "/assets/booking_ristourne/css/booking_ristourne.css"
# web_include_js = "/assets/booking_ristourne/js/booking_ristourne.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "booking_ristourne/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# Bandeau permanent « Ristourne appliquée » sur la commande : le Client Script « Ristourne »
# (fixture) applique la remise mais ne laisse aucune trace visible une fois la commande validée.
# ⚠️ Servi depuis le meta de formulaire mis en cache : `bench clear-cache` après toute évolution.
doctype_js = {
    # Deux fichiers : le bandeau de la ristourne, puis la cagnotte « Projets » (apporteur, bandeau, relevé).
    "Sales Order": ["public/js/sales_order_ristourne_bandeau.js", "public/js/sales_order_projets.js"],
    # Bouton « Cagnotte Projets » sur la fiche d'un client pro (le même relevé que depuis la commande).
    # + « Voir comme le client » : l'aperçu de /fiche_client pour tout employé, sans code SMS (apercu_fiche.py).
    "Customer": ["public/js/customer_projets.js", "public/js/customer_apercu_fiche.js"],
}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "booking_ristourne/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "booking_ristourne.utils.jinja_methods",
# 	"filters": "booking_ristourne.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "booking_ristourne.install.before_install"
# after_install = "booking_ristourne.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "booking_ristourne.uninstall.before_uninstall"
# after_uninstall = "booking_ristourne.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "booking_ristourne.utils.before_app_install"
# after_app_install = "booking_ristourne.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "booking_ristourne.utils.before_app_uninstall"
# after_app_uninstall = "booking_ristourne.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "booking_ristourne.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Scheduled Tasks
# ---------------

# scheduler_events = {
# 	"all": [
# 		"booking_ristourne.tasks.all"
# 	],
# 	"daily": [
# 		"booking_ristourne.tasks.daily"
# 	],
# 	"hourly": [
# 		"booking_ristourne.tasks.hourly"
# 	],
# 	"weekly": [
# 		"booking_ristourne.tasks.weekly"
# 	],
# 	"monthly": [
# 		"booking_ristourne.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "booking_ristourne.install.before_tests"

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "booking_ristourne.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "booking_ristourne.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["booking_ristourne.utils.before_request"]
# after_request = ["booking_ristourne.utils.after_request"]

# Job Events
# ----------
# before_job = ["booking_ristourne.utils.before_job"]
# after_job = ["booking_ristourne.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"booking_ristourne.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

after_migrate = [
    "booking_ristourne.pos_setup.sync_pos_profiles",
    # Onglet « Identité & impression » d'AquaWorld Settings : valeurs d'origine au premier passage.
    "booking_ristourne.impression.initialiser",
    # Cagnotte « Projets » : taux, groupes et règle du client nouveau posés une fois (projets.py).
    "booking_ristourne.projets.poser_defauts",
]

# Formats d'impression : coordonnées de la société et marges lues dans AquaWorld Settings (impression.py).
jinja = {
    "methods": [
        "booking_ristourne.impression.aqua_identite",
        "booking_ristourne.impression.aqua_prix_liste",
        "booking_ristourne.impression.aqua_marges_css",
        "booking_ristourne.impression.aqua_pied_page",
        # Description de l'article resserrée (listes et tableaux) sur devis, commande, BL et facture.
        "booking_ristourne.impression.aqua_description",
    ],
}

fixtures = [
    # ---- Scripts ----
    {
        "doctype": "Server Script",
        "filters": [
            ["module", "=", "Booking Ristourne"],
        ],
    },
    {
        "doctype": "Client Script",
        "filters": [
            ["module", "=", "Booking Ristourne"],
        ],
    },

    # Print Formats
    {
        "doctype": "Print Format",
        "filters": [
            ["name", "in", [
                "Aqua World BC", "Aqua World BL", "Aqua world Devis", "Aqua World Facture",
                "Liste prix client",
                # Catalogue des « Liste prix documents » : attributs des variantes sous le nom de l'article (11/11/2026).
                "Liste des prix",
            ]]
        ]
    },

    # ---- Customisations de champs ----
    {
        "doctype": "Custom Field",
        "filters": [
            ["dt", "in", ["Customer", "Sales Order", "Liste prix documents", "Articles doc"]],
            ["fieldname", "in", [
                "custom_autoriser_acces_fiche_client",
                "custom_fiche_client_token",
                # « Ristourne comptée avec » : comptes liés, achats additionnés et cagnotte commune (comptes_lies.py)
                "custom_ristourne_avec",
                "custom_ristourne_disponible",
                "custom_appliquer_ristourne",
                # Cagnotte « Projets » (projets.py) : l'apporteur sur la commande du client final, l'utilisation sur
                # la commande du pro.
                "custom_apporte_par", "custom_taux_projet", "custom_projet_note",
                "custom_projets_disponible", "custom_appliquer_projets", "custom_projets_applied_amount",
                "custom_client",
                # lignes de « Liste prix client » (fiche client) : quantité, remises, total
                "custom_quantite", "custom_prix_standard", "custom_remise_standard",
                "custom_remise_quantite", "custom_prochain_palier", "custom_total_ttc",
            ]],
        ],
    },
    {
        "doctype": "Property Setter",
        "filters": [
            ["doc_type", "in", ["Customer", "Sales Order"]],
        ],
    },
    # NOTE : « Tache de travail » ne doit PLUS être en fixtures ici — il
    # appartient à customization_app (fichier module customize_erpnext/doctype/
    # tache_de_travail). Une deuxième entrée DocType écrasait aussi le fichier
    # doctype.json de la première (seule la dernière survivait), et l'import
    # fixture d'un DocType standard plante en prod sans developer_mode.
    {
        "doctype": "DocType",
        "filters": [
            ["module", "=", "Booking Ristourne"],
        ],
    },

    # ---- Permissions POS Manager (catalogue.pos) ----
    {
        "doctype": "Custom DocPerm",
        "filters": [
            ["role", "=", "POS Manager"],
        ],
    },
]
scheduler_events = {
    "cron": {
        # ┌─ minute (0)
        # │ ┌─ hour (10)
        # │ │ ┌─ day of month (1)
        # │ │ │ ┌─ month (1 = January)
        # │ │ │ │ ┌─ day of week (* = any)
        # │ │ │ │ │
        "0 10 1 1 *": [
            "booking_ristourne.jobs.yearly_generate_ristournes_job"
        ]
    },
    # Cagnotte « Projets » : un projet livré et payé devient disponible pour le pro qui l'a apporté.
    "hourly": ["booking_ristourne.projets.liberer"],
}
doc_events = {
    "Sales Order": {
        # Cagnotte « Projets » (projets.py) : contrôle de l'apporteur et de ce que le pro utilise.
        "validate": "booking_ristourne.projets.valider_commande",
        "on_submit": ["booking_ristourne.sales_order.on_sales_order_submit",
                      "booking_ristourne.projets.apres_validation"],
        "before_cancel": ["booking_ristourne.sales_order.on_sales_order_cancel",
                          "booking_ristourne.projets.avant_annulation"],
    },
    # Le gain de l'apporteur se calcule sur ce qui est réellement livré (retours déduits).
    "Delivery Note": {
        "on_submit": "booking_ristourne.projets.bl_change",
        "on_cancel": "booking_ristourne.projets.bl_change",
    },
    # Comptes liés pour la ristourne : une liaison à un seul niveau (comptes_lies.py).
    "Customer": {"validate": "booking_ristourne.comptes_lies.valider_client"},
    # product-search prévenu tout de suite (travail n° 24) ; inerte tant que product_search_webhook_url et
    # product_search_webhook_secret ne sont pas dans site_config (product_search_index.py).
    "Item": {
        "on_update": "booking_ristourne.product_search_index.apres_enregistrement",
        "after_rename": "booking_ristourne.product_search_index.apres_renommage",
        "on_trash": "booking_ristourne.product_search_index.a_la_suppression",
    },
}
