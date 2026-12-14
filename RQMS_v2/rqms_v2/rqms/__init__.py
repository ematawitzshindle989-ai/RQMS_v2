"""RQMS v2 Flask application factory."""

import logging
import os

from flask import Flask, jsonify, render_template, request

from config import BASE_DIR, Config, secret_key_problem
from rqms import db, security
from rqms.queue import QueueError
from rqms.validation import ValidationError

CONTENT_SECURITY_POLICY = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
    "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'self'; "
    "form-action 'self'; frame-ancestors 'none'"
)


def _wants_json():
    return request.path.startswith("/api/")


def create_app(overrides=None):
    app = Flask(
        __name__,
        template_folder=os.path.join(BASE_DIR, "templates"),
        static_folder=os.path.join(BASE_DIR, "static"),
    )
    app.config.from_object(Config)
    if overrides:
        app.config.update(overrides)

    problem = secret_key_problem(app.config["SECRET_KEY"])
    if problem and not app.config.get("TESTING"):
        raise RuntimeError(problem + " Run 'python init_db.py --secret' to generate one in .env.")

    from rqms.routes_api import api
    from rqms.routes_pages import pages

    app.register_blueprint(pages)
    app.register_blueprint(api)

    @app.before_request
    def _csrf():
        return security.verify_csrf()

    @app.after_request
    def _headers(response):
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        if not request.path.startswith("/static/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.context_processor
    def _template_globals():
        return {
            "csrf_token": security.csrf_token,
            "current_user": security.current_user(),
            "hospital_name": app.config["HOSPITAL_NAME"],
            "department_name": app.config["DEPARTMENT_NAME"],
        }

    @app.errorhandler(ValidationError)
    def _validation_error(exc):
        if _wants_json():
            return jsonify({"success": False, "code": "invalid", "field": exc.field, "message": str(exc)}), 400
        return render_template("error.html", title="Invalid request", message=str(exc)), 400

    @app.errorhandler(QueueError)
    def _queue_error(exc):
        if _wants_json():
            return jsonify({"success": False, "code": "conflict", "message": str(exc)}), exc.status_code
        return render_template("error.html", title="Not available", message=str(exc)), exc.status_code

    @app.errorhandler(db.DatabaseNotReady)
    def _db_error(exc):
        logging.getLogger("rqms").error("Database not ready: %s", exc)
        message = "The database is not available. Start MySQL in the XAMPP Control Panel and try again."
        if _wants_json():
            return jsonify({"success": False, "code": "database", "message": message}), 503
        return render_template("error.html", title="Database unavailable", message=message), 503

    @app.errorhandler(403)
    def _forbidden(_):
        if _wants_json():
            return jsonify({"success": False, "code": "forbidden", "message": "Not allowed."}), 403
        return render_template("error.html", title="Not allowed", message="Your account cannot open this page."), 403

    @app.errorhandler(404)
    def _not_found(_):
        if _wants_json():
            return jsonify({"success": False, "code": "not_found", "message": "Not found."}), 404
        return render_template("error.html", title="Page not found", message="Check the address and try again."), 404

    @app.errorhandler(405)
    def _not_allowed(_):
        return jsonify({"success": False, "code": "method", "message": "Method not allowed."}), 405

    @app.errorhandler(500)
    def _server_error(exc):
        logging.getLogger("rqms").exception("Unhandled error: %s", exc)
        message = "Something went wrong on the server. The error was logged; please try again."
        if _wants_json():
            return jsonify({"success": False, "code": "server_error", "message": message}), 500
        return render_template("error.html", title="Server error", message=message), 500

    if not app.config.get("TESTING"):
        ok, message = db.check_schema()
        if not ok:
            raise RuntimeError(message)
        if app.config.get("START_SMS_WORKER"):
            from rqms import sms_worker

            sms_worker.start()

    return app
