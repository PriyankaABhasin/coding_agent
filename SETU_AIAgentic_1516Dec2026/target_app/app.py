# ======================================================================
#  INTENTIONALLY VULNERABLE TRAINING APP. DO NOT DEPLOY.
#
#  This clinic app exists only as review material for the "Security &
#  Compliance Review Agent" course. Later commits deliberately plant
#  security and compliance flaws in it. It binds to 127.0.0.1 only and
#  must never be deployed, exposed to a network, or reused.
# ======================================================================
"""Clinic records service: login, patient lookup, search and report download."""

import logging
import os

from flask import Flask, abort, jsonify, request, send_from_directory, session
from werkzeug.security import check_password_hash

import config
import db
from auth import login_required

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("clinic")

app = Flask(__name__)
app.config["SECRET_KEY"] = config.SECRET_KEY
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
db.init_app(app)


@app.route("/health")
def health():
    return jsonify(status="ok")


@app.route("/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or request.form
    username = data.get("username", "")
    password = data.get("password", "")
    row = db.get_db().execute(
        "SELECT id, password_hash FROM users WHERE username = ?", (username,)
    ).fetchone()
    if row is None or not check_password_hash(row["password_hash"], password):
        abort(401)
    session.clear()
    session["user_id"] = row["id"]
    return jsonify(status="ok")


@app.route("/patients/<int:patient_id>")
@login_required
def get_patient(patient_id):
    row = db.get_db().execute(
        "SELECT id, name, dob, email, diagnosis, notes FROM patients WHERE id = ?",
        (patient_id,),
    ).fetchone()
    if row is None:
        abort(404)
    return jsonify(dict(row))


@app.route("/search")
@login_required
def search():
    term = request.args.get("q", "")
    rows = db.get_db().execute(
        "SELECT id, name, dob FROM patients WHERE name LIKE ? ORDER BY name",
        (f"%{term}%",),
    ).fetchall()
    return jsonify([dict(r) for r in rows])


@app.route("/download")
@login_required
def download():
    name = request.args.get("file", "")
    # Plain file names only: anything with a directory part is refused, and
    # send_from_directory re-checks that the path stays inside REPORTS_DIR.
    if not name or os.path.basename(name) != name or name.startswith("."):
        abort(400)
    return send_from_directory(config.REPORTS_DIR, name, as_attachment=True)


if __name__ == "__main__":
    db.init_db()
    app.run(host="127.0.0.1", port=5000, debug=False)
