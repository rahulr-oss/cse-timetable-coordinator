
import os
import sqlite3
from functools import wraps

from dotenv import load_dotenv
from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session,
    g
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from services.excel_importer import process_excel
from services.availability_engine import search_availability


# ---------------------------------------------------------------------------
# Environment Configuration
# ---------------------------------------------------------------------------

load_dotenv()

app = Flask(__name__)

with app.app_context():
    init_db()


# ---------------------------------------------------------------------------
# Storage Configuration (Local + Render)
# ---------------------------------------------------------------------------

# Render deployment defaults to /var/data.
# Local development defaults to the project database folder.

if os.environ.get("RENDER"):
    DEFAULT_DATA_DIR = "/var/data"
else:
    DEFAULT_DATA_DIR = "database"

DATA_DIR = os.environ.get("DATA_DIR", DEFAULT_DATA_DIR)

UPLOAD_DIR = os.environ.get(
    "UPLOAD_DIR",
    os.path.join(DATA_DIR, "uploads")
)

DATABASE = os.environ.get(
    "DATABASE",
    os.path.join(DATA_DIR, "timetable.db")
)

# Ensure storage directories exist.
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(UPLOAD_DIR, exist_ok=True)


# ---------------------------------------------------------------------------
# Flask Secret Key
# ---------------------------------------------------------------------------

app.secret_key = os.environ.get("FLASK_SECRET_KEY")

if not app.secret_key:
    raise RuntimeError(
        "Missing FLASK_SECRET_KEY in environment or .env"
    )


# ---------------------------------------------------------------------------
# Coordinator Authentication Configuration
# ---------------------------------------------------------------------------

COORDINATOR_USERNAME = os.environ.get("COORDINATOR_USERNAME")
COORDINATOR_PASSWORD = os.environ.get("COORDINATOR_PASSWORD")

if not COORDINATOR_USERNAME or not COORDINATOR_PASSWORD:
    raise RuntimeError(
        "Missing COORDINATOR_USERNAME or COORDINATOR_PASSWORD "
        "in environment or .env"
    )

COORDINATOR_PASSWORD_HASH = generate_password_hash(
    COORDINATOR_PASSWORD
)


# ---------------------------------------------------------------------------
# Database Connection Management
# ---------------------------------------------------------------------------

def get_db():

    db = getattr(g, "_database", None)

    if db is None:

        os.makedirs(DATA_DIR, exist_ok=True)

        db = g._database = sqlite3.connect(DATABASE)

        db.row_factory = sqlite3.Row

        # Enable foreign key constraints.
        db.execute("PRAGMA foreign_keys = ON")

    return db


@app.teardown_appcontext
def close_db(exception=None):

    db = g.pop("_database", None)

    if db is not None:
        db.close()


# ---------------------------------------------------------------------------
# Database Initialization
# ---------------------------------------------------------------------------

def init_db():

    os.makedirs(DATA_DIR, exist_ok=True)

    db = get_db()

    db.execute('''
        CREATE TABLE IF NOT EXISTS faculty (
            id TEXT PRIMARY KEY,
            name TEXT,
            weekly_workload INTEGER
        )
    ''')

    db.execute('''
        CREATE TABLE IF NOT EXISTS timetable (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            faculty_id TEXT,
            day TEXT,
            period INTEGER,
            subject_details TEXT,
            is_occupied BOOLEAN,
            FOREIGN KEY(faculty_id) REFERENCES faculty(id)
        )
    ''')

    db.execute('''
        CREATE TABLE IF NOT EXISTS substitutions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT,
            orig_faculty TEXT,
            sub_faculty TEXT,
            day TEXT,
            period INTEGER,
            status TEXT
        )
    ''')

    db.commit()


# ---------------------------------------------------------------------------
# Coordinator Authentication
# ---------------------------------------------------------------------------

def is_coordinator_logged_in():

    return session.get("coordinator_logged_in") is True


def require_coordinator(f):

    @wraps(f)
    def decorated_function(*args, **kwargs):

        if not is_coordinator_logged_in():

            flash(
                "Please log in as coordinator to access Import Excel.",
                "warning"
            )

            return redirect(
                url_for("login", next=request.path)
            )

        return f(*args, **kwargs)

    return decorated_function


@app.context_processor
def inject_auth_context():

    logged_in = is_coordinator_logged_in()

    return {
        "show_import_module": logged_in,
        "coordinator_logged_in": logged_in,
        "coordinator_user": session.get("coordinator_user", "")
    }


# ---------------------------------------------------------------------------
# Login Route
# ---------------------------------------------------------------------------

@app.route("/login", methods=["GET", "POST"])
def login():

    if is_coordinator_logged_in():
        return redirect(url_for("import_excel"))

    next_url = (
        request.args.get("next")
        or request.form.get("next")
        or url_for("import_excel")
    )

    # Prevent external redirect attacks.
    if not next_url.startswith("/") or next_url.startswith("//"):
        next_url = url_for("import_excel")

    if request.method == "POST":

        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if (
            username == COORDINATOR_USERNAME
            and check_password_hash(
                COORDINATOR_PASSWORD_HASH,
                password
            )
        ):

            session.clear()

            session["coordinator_logged_in"] = True
            session["coordinator_user"] = username

            flash(
                "Coordinator login successful.",
                "success"
            )

            return redirect(next_url)

        flash(
            "Invalid coordinator credentials.",
            "danger"
        )

    return render_template(
        "login.html",
        next_url=next_url
    )


# ---------------------------------------------------------------------------
# Logout Route
# ---------------------------------------------------------------------------

@app.route("/logout")
def logout():

    session.pop("coordinator_logged_in", None)
    session.pop("coordinator_user", None)

    flash(
        "Logged out from coordinator session.",
        "info"
    )

    return redirect(url_for("search"))


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------

@app.route("/")
def dashboard():

    db = get_db()

    faculty_count = db.execute(
        "SELECT COUNT(*) FROM faculty"
    ).fetchone()[0]

    return render_template(
        "dashboard.html",
        faculty_count=faculty_count
    )


# ---------------------------------------------------------------------------
# Faculty Availability Search
# ---------------------------------------------------------------------------

@app.route("/search", methods=["GET", "POST"])
def search():

    results = []

    req_day = ""
    req_period = ""

    if request.method == "POST":

        req_day = request.form.get("day")
        req_period = request.form.get("period")

        if not req_day or not req_period:
            flash("Please select a day and period.", "warning")
        else:
            try:
                period = int(req_period)

                if period < 1 or period > 8:
                    raise ValueError

                results = search_availability(
                    req_day,
                    period,
                    get_db()
                )

            except ValueError:
                flash("Invalid period selected.", "danger")

    return render_template(
        "search.html",
        results=results,
        req_day=req_day,
        req_period=req_period
    )


# ---------------------------------------------------------------------------
# Faculty Locator
# ---------------------------------------------------------------------------

@app.route("/locator", methods=["GET", "POST"])
def locator():

    results = []

    searched = False

    req_day = ""
    req_period = ""
    req_query = ""

    if request.method == "POST":

        searched = True

        req_day = request.form.get("day")
        req_period = request.form.get("period")
        req_query = request.form.get("query", "").strip()

        try:

            period = int(req_period)

            if not req_day or period < 1 or period > 8:
                raise ValueError

            db = get_db()

            search_term = f"%{req_query}%"

            sql = '''
                SELECT
                    f.id,
                    f.name,
                    f.weekly_workload,
                    COALESCE(t.subject_details, 'Free') AS subject_details,
                    COALESCE(t.is_occupied, 0) AS is_occupied

                FROM faculty f

                LEFT JOIN timetable t
                    ON f.id = t.faculty_id
                    AND t.day = ?
                    AND t.period = ?

                WHERE f.id LIKE ?
                    OR f.name LIKE ?

                ORDER BY f.name ASC
            '''

            results = db.execute(
                sql,
                (
                    req_day,
                    period,
                    search_term,
                    search_term
                )
            ).fetchall()

        except (ValueError, TypeError):
            flash("Please select a valid day and period.", "danger")

    return render_template(
        "locator.html",
        results=results,
        searched=searched,
        req_day=req_day,
        req_period=req_period,
        req_query=req_query
    )


# ---------------------------------------------------------------------------
# Excel Import (Coordinator Only)
# ---------------------------------------------------------------------------

@app.route("/import", methods=["GET", "POST"])
@require_coordinator

# ---------------------------------------------------------------------------
# Excel Import (Coordinator Only)
# ---------------------------------------------------------------------------

@app.route("/import", methods=["GET", "POST"])
@require_coordinator
def import_excel():

    if request.method == "POST":

        file = request.files.get("file")

        if not file or not file.filename:
            flash("Please select an Excel file.", "warning")
            return redirect(url_for("import_excel"))

        filename = secure_filename(file.filename)

        if not filename.lower().endswith((".xls", ".xlsx")):
            flash(
                "Invalid file format. Upload .xlsx or .xls",
                "danger"
            )
            return redirect(url_for("import_excel"))

        try:
            # Save uploaded Excel file in the configured upload directory.
            os.makedirs(UPLOAD_DIR, exist_ok=True)

            filepath = os.path.join(UPLOAD_DIR, filename)

            file.save(filepath)

            # Process uploaded Excel file and update database.
            success, message = process_excel(
                filepath,
                get_db()
            )

            flash(
                message,
                "success" if success else "danger"
            )

        except Exception:
            app.logger.exception("Excel import failed")

            flash(
                "An error occurred while importing the Excel file.",
                "danger"
            )

        return redirect(url_for("dashboard"))

    return render_template("import.html")



# ---------------------------------------------------------------------------
# Individual Faculty Timetable
# ---------------------------------------------------------------------------

@app.route("/faculty/<faculty_id>")
def view_timetable(faculty_id):

    db = get_db()

    faculty = db.execute(
        "SELECT * FROM faculty WHERE id = ?",
        (faculty_id.strip(),)
    ).fetchone()

    if not faculty:
        return "Faculty not found", 404

    entries = db.execute(
        '''
            SELECT
                day,
                period,
                subject_details,
                is_occupied

            FROM timetable

            WHERE faculty_id = ?
        ''',
        (faculty["id"],)
    ).fetchall()

    days = [
        "Monday",
        "Tuesday",
        "Wednesday",
        "Thursday",
        "Friday",
        "Saturday"
    ]

    schedule = {
        day: {
            period: "Free"
            for period in range(1, 9)
        }
        for day in days
    }

    for entry in entries:

        day = entry["day"]
        period = entry["period"]

        if (
            day in schedule
            and period in schedule[day]
            and entry["is_occupied"]
        ):

            schedule[day][period] = entry["subject_details"]

    # Display lunch in Period 4 when no class is scheduled.
    for day in days:

        if schedule[day][4] == "Free":
            schedule[day][4] = "Lunch"

    return render_template(
        "timetable.html",
        faculty=faculty,
        schedule=schedule,
        days=days
    )


# ---------------------------------------------------------------------------
# Application Entry Point
# ---------------------------------------------------------------------------

if __name__ == "__main__":

    init_db()

    # Local development only.
    # Production deployment uses Gunicorn.
    app.run(
        host="127.0.0.1",
        port=int(os.environ.get("PORT", 5000)),
        debug=False
    )
