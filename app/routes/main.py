from flask import Blueprint, render_template
from app.services.about import model_sections, data_facts
main_bp = Blueprint("main", __name__)


@main_bp.route("/")
def dashboard():
    return render_template("dashboard.html", active="dashboard")


@main_bp.route("/forecast")
def forecast():
    return render_template("forecast.html", active="forecast")


@main_bp.route("/check-risk")
def check_risk():
    return render_template("check_risk.html", active="check")


@main_bp.route("/history")
def history():
    return render_template("history.html", active="history")


@main_bp.route("/about")
def about():
    return render_template("about.html", active="about", sections=model_sections(), facts=data_facts())

@main_bp.route("/admin/train")
def admin_train():
    return render_template("admin_train.html", active="train")

@main_bp.route("/admin/data")
def admin_data():
    return render_template("admin_data.html", active="data")

@main_bp.route("/admin/quality")
def admin_quality():
    return render_template("admin_quality.html", active="quality")

@main_bp.route("/alerts")
def alerts_page():
    return render_template("alerts.html", active="alerts")