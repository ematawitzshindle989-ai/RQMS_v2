"""HTML pages. Data is loaded by each page's JavaScript from /api/*."""

from flask import Blueprint, current_app, redirect, render_template, url_for

from rqms import queue, results, security
from rqms.security import page_admin_required, page_login_required

pages = Blueprint("pages", __name__)


@pages.route("/")
def login_page():
    user = security.current_user()
    if user:
        if user["mustChangePassword"]:
            return redirect(url_for("pages.change_password_page"))
        return redirect(url_for("pages.dashboard_page"))
    return render_template(
        "login.html",
        max_failed=current_app.config["MAX_FAILED_LOGINS"],
        lockout_minutes=current_app.config["LOCKOUT_MINUTES"],
    )


@pages.route("/change-password")
@page_login_required(allow_password_change=True)
def change_password_page():
    return render_template("change_password.html", active="password")


@pages.route("/dashboard")
@page_login_required
def dashboard_page():
    return render_template("dashboard.html", active="dashboard")


@pages.route("/patients")
@page_login_required
def patients_page():
    return render_template("patients.html", active="patients")


@pages.route("/results")
@page_login_required
def results_page():
    return render_template("results.html", active="results")


@pages.route("/analytics")
@page_login_required
def analytics_page():
    return render_template("analytics.html", active="analytics")


@pages.route("/admin")
@page_admin_required
def admin_page():
    return render_template("admin.html", active="admin")


@pages.route("/display")
def display_page():
    """Public waiting-area screen (shows queue numbers and rooms only)."""
    return render_template("display.html")


# Old v1 addresses keep working.
@pages.route("/results-release")
def old_results():
    return redirect(url_for("pages.results_page"))


@pages.route("/staff-analytics")
def old_analytics():
    return redirect(url_for("pages.analytics_page"))


@pages.route("/account-handler")
def old_admin():
    return redirect(url_for("pages.admin_page"))


# --- Printable pages (58 mm thermal printer) --------------------------------------------

@pages.route("/print/ticket/<int:visit_id>")
@page_login_required
def print_ticket(visit_id):
    return render_template("print/ticket.html", ticket=queue.ticket(visit_id))


@pages.route("/print/release/<int:visit_id>")
@page_login_required
def print_release(visit_id):
    return render_template("print/release_slip.html", slip=results.release_slip(visit_id))
