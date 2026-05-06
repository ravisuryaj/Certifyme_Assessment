import os
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import Flask, jsonify, request, send_from_directory, session
from werkzeug.security import check_password_hash, generate_password_hash


BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DB_PATH = os.path.join(BASE_DIR, "admin_portal.db")
CATEGORY_VALUES = {"technology", "business", "design", "marketing", "data", "other"}
RESET_SUCCESS_MESSAGE = "If that email is registered, a password reset link has been generated."

app = Flask(__name__, static_folder="sky", static_url_path="")
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", secrets.token_hex(32))
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    with get_db() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS admins (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS password_resets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_id INTEGER NOT NULL,
                token TEXT NOT NULL UNIQUE,
                expires_at TEXT NOT NULL,
                used_at TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (admin_id) REFERENCES admins(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS opportunities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                duration TEXT NOT NULL,
                start_date TEXT NOT NULL,
                description TEXT NOT NULL,
                skills TEXT NOT NULL,
                category TEXT NOT NULL,
                future_opportunities TEXT NOT NULL,
                max_applicants INTEGER,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (admin_id) REFERENCES admins(id) ON DELETE CASCADE
            );
            """
        )


def admin_from_row(row):
    return {"id": row["id"], "fullName": row["full_name"], "email": row["email"]}


def opportunity_from_row(row):
    return {
        "id": row["id"],
        "name": row["name"],
        "duration": row["duration"],
        "startDate": row["start_date"],
        "description": row["description"],
        "skills": [skill.strip() for skill in row["skills"].split(",") if skill.strip()],
        "category": row["category"],
        "futureOpportunities": row["future_opportunities"],
        "maxApplicants": row["max_applicants"],
    }


def current_admin_id():
    return session.get("admin_id")


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_admin_id():
            return jsonify({"error": "Authentication required"}), 401
        return view(*args, **kwargs)

    return wrapped


def request_json():
    return request.get_json(silent=True) or {}


def is_valid_email(email):
    return bool(re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", email or ""))


def validate_opportunity(data):
    required = ["name", "duration", "startDate", "description", "skills", "category", "futureOpportunities"]
    missing = [field for field in required if not str(data.get(field, "")).strip()]
    if missing:
        return "Please fill all required fields"

    skills = data.get("skills")
    if isinstance(skills, list):
        skills_list = [str(skill).strip() for skill in skills if str(skill).strip()]
    else:
        skills_list = [skill.strip() for skill in str(skills).split(",") if skill.strip()]
    if not skills_list:
        return "Please fill all required fields"

    if data.get("category") not in CATEGORY_VALUES:
        return "Please select a valid category"

    max_applicants = data.get("maxApplicants")
    if max_applicants not in (None, ""):
        try:
            if int(max_applicants) < 0:
                return "Maximum applicants cannot be negative"
        except (TypeError, ValueError):
            return "Maximum applicants must be a number"

    return None


@app.route("/")
def index():
    return send_from_directory(app.static_folder, "admin.html")


@app.route("/api/auth/signup", methods=["POST"])
def signup():
    data = request_json()
    full_name = str(data.get("fullName", "")).strip()
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))
    confirm_password = str(data.get("confirmPassword", ""))

    if not full_name or not email or not password or not confirm_password:
        return jsonify({"error": "All fields are required"}), 400
    if not is_valid_email(email):
        return jsonify({"error": "Please enter a valid email address"}), 400
    if len(password) < 8:
        return jsonify({"error": "Password must be at least 8 characters"}), 400
    if password != confirm_password:
        return jsonify({"error": "Passwords do not match"}), 400

    try:
        with get_db() as db:
            db.execute(
                "INSERT INTO admins (full_name, email, password_hash) VALUES (?, ?, ?)",
                (full_name, email, generate_password_hash(password)),
            )
    except sqlite3.IntegrityError:
        return jsonify({"error": "An account with this email already exists"}), 409

    return jsonify({"message": "Account created successfully"})


@app.route("/api/auth/login", methods=["POST"])
def login():
    data = request_json()
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))
    remember = bool(data.get("remember"))

    with get_db() as db:
        admin = db.execute("SELECT * FROM admins WHERE email = ?", (email,)).fetchone()

    if not admin or not check_password_hash(admin["password_hash"], password):
        return jsonify({"error": "Invalid email or password"}), 401

    session.clear()
    session.permanent = remember
    session["admin_id"] = admin["id"]
    return jsonify({"message": "Login successful", "admin": admin_from_row(admin)})


@app.route("/api/auth/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"message": "Signed out successfully"})


@app.route("/api/auth/me")
def me():
    admin_id = current_admin_id()
    if not admin_id:
        return jsonify({"admin": None})
    with get_db() as db:
        admin = db.execute("SELECT id, full_name, email FROM admins WHERE id = ?", (admin_id,)).fetchone()
    return jsonify({"admin": admin_from_row(admin) if admin else None})


@app.route("/api/auth/forgot-password", methods=["POST"])
def forgot_password():
    data = request_json()
    email = str(data.get("email", "")).strip().lower()
    if not is_valid_email(email):
        return jsonify({"error": "Please enter a valid email address"}), 400

    with get_db() as db:
        admin = db.execute("SELECT id, email FROM admins WHERE email = ?", (email,)).fetchone()
        if admin:
            token = secrets.token_urlsafe(32)
            expires_at = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
            db.execute(
                "INSERT INTO password_resets (admin_id, token, expires_at) VALUES (?, ?, ?)",
                (admin["id"], token, expires_at),
            )
            app.logger.info("Password reset link for %s: /reset-password/%s", admin["email"], token)

    return jsonify({"message": RESET_SUCCESS_MESSAGE})


@app.route("/reset-password/<token>")
def reset_password_link(token):
    with get_db() as db:
        reset = db.execute("SELECT * FROM password_resets WHERE token = ?", (token,)).fetchone()
    if not reset:
        return "Invalid reset link.", 404

    expires_at = datetime.fromisoformat(reset["expires_at"])
    if reset["used_at"] or expires_at < datetime.now(timezone.utc):
        return "This reset link has expired. Please request a new one.", 400
    return "Reset link is valid. Password update form is not required for this stage."


@app.route("/api/opportunities")
@login_required
def list_opportunities():
    with get_db() as db:
        rows = db.execute(
            "SELECT * FROM opportunities WHERE admin_id = ? ORDER BY created_at DESC, id DESC",
            (current_admin_id(),),
        ).fetchall()
    return jsonify({"opportunities": [opportunity_from_row(row) for row in rows]})


@app.route("/api/opportunities", methods=["POST"])
@login_required
def create_opportunity():
    data = request_json()
    error = validate_opportunity(data)
    if error:
        return jsonify({"error": error}), 400

    skills = data.get("skills")
    skills_text = ", ".join(skills) if isinstance(skills, list) else str(skills)
    max_applicants = data.get("maxApplicants")
    max_applicants = int(max_applicants) if max_applicants not in (None, "") else None

    with get_db() as db:
        cursor = db.execute(
            """
            INSERT INTO opportunities
                (admin_id, name, duration, start_date, description, skills, category, future_opportunities, max_applicants)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                current_admin_id(),
                str(data["name"]).strip(),
                str(data["duration"]).strip(),
                str(data["startDate"]).strip(),
                str(data["description"]).strip(),
                skills_text,
                data["category"],
                str(data["futureOpportunities"]).strip(),
                max_applicants,
            ),
        )
        row = db.execute("SELECT * FROM opportunities WHERE id = ?", (cursor.lastrowid,)).fetchone()

    return jsonify({"opportunity": opportunity_from_row(row)}), 201


@app.route("/api/opportunities/<int:opportunity_id>", methods=["PUT"])
@login_required
def update_opportunity(opportunity_id):
    data = request_json()
    error = validate_opportunity(data)
    if error:
        return jsonify({"error": error}), 400

    skills = data.get("skills")
    skills_text = ", ".join(skills) if isinstance(skills, list) else str(skills)
    max_applicants = data.get("maxApplicants")
    max_applicants = int(max_applicants) if max_applicants not in (None, "") else None

    with get_db() as db:
        existing = db.execute(
            "SELECT id FROM opportunities WHERE id = ? AND admin_id = ?",
            (opportunity_id, current_admin_id()),
        ).fetchone()
        if not existing:
            return jsonify({"error": "Opportunity not found"}), 404
        db.execute(
            """
            UPDATE opportunities
            SET name = ?, duration = ?, start_date = ?, description = ?, skills = ?,
                category = ?, future_opportunities = ?, max_applicants = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND admin_id = ?
            """,
            (
                str(data["name"]).strip(),
                str(data["duration"]).strip(),
                str(data["startDate"]).strip(),
                str(data["description"]).strip(),
                skills_text,
                data["category"],
                str(data["futureOpportunities"]).strip(),
                max_applicants,
                opportunity_id,
                current_admin_id(),
            ),
        )
        row = db.execute("SELECT * FROM opportunities WHERE id = ?", (opportunity_id,)).fetchone()

    return jsonify({"opportunity": opportunity_from_row(row)})


@app.route("/api/opportunities/<int:opportunity_id>", methods=["DELETE"])
@login_required
def delete_opportunity(opportunity_id):
    with get_db() as db:
        cursor = db.execute(
            "DELETE FROM opportunities WHERE id = ? AND admin_id = ?",
            (opportunity_id, current_admin_id()),
        )
        if cursor.rowcount == 0:
            return jsonify({"error": "Opportunity not found"}), 404
    return jsonify({"message": "Opportunity deleted successfully"})


init_db()

if __name__ == "__main__":
    app.run(debug=True)
