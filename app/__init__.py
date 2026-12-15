from flask import Flask, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

from config import Config

MESSAGES = {
    404: ("Page not found", "That address does not exist. Use the menu on the left to find what you need."),
    405: ("Method not allowed", "This address does not accept that kind of request."),
    500: ("Something went wrong", "The server hit an unexpected problem. Nothing you entered was lost "
                                  "if it was already saved to History. Try again in a moment."),
}


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    from .routes.main import main_bp
    from .routes.api import api_bp
    app.register_blueprint(main_bp)
    app.register_blueprint(api_bp, url_prefix="/api")
    from .routes.admin import admin_bp
    app.register_blueprint(admin_bp, url_prefix="/api/admin")

    @app.context_processor
    def inject_week():
        try:
            from .db import query
            w = query("SELECT MAX(week_start) AS w FROM cases_weekly")[0]["w"]
            if w:
                iso = w.isocalendar()
                return {"latest_week_label": f"DATA THROUGH WEEK {iso[1]} / {iso[0]}"}
        except Exception:
            pass
        return {"latest_week_label": "NO DATA LOADED"}

    @app.errorhandler(HTTPException)
    def http_error(e):
        code = e.code or 500
        title, text = MESSAGES.get(code, (e.name, e.description))
        if request.path.startswith("/api/"):
            return jsonify(error=title, detail=text), code
        return render_template("error.html", code=code, title=title, text=text), code

    return app