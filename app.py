import os
import secrets
import shutil
import calendar as month_calendar
from datetime import date, datetime, timedelta
from functools import wraps
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from flask import (
    Flask, abort, flash, g, redirect, render_template, request,
    session, url_for, send_from_directory
)
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__, instance_relative_config=True)
Path(app.instance_path).mkdir(parents=True, exist_ok=True)
key_path = Path(app.instance_path) / "secret.key"
if not key_path.exists():
    try:
        with key_path.open("x") as f:
            f.write(secrets.token_hex(32))
    except FileExistsError:
        pass
app.secret_key = os.environ.get("SPORTLIFE_SECRET") or key_path.read_text().strip()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  MAX_CONTENT_LENGTH=100 * 1024 * 1024)

CATEGORIES = ["Кардио", "Күш жаттығуы", "Созылу", "Басқа"]
ALLOWED_VIDEO_EXTENSIONS = {".mp4", ".webm", ".mov"}

# Бейне файлдары жоба ZIP архивінен бөлек тұрақты бумада сақталады.
# Қажет болса, SPORTLIFE_MEDIA_DIR арқылы басқа сақтау орнын көрсетуге болады.
_default_media_root = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
VIDEO_UPLOAD_DIR = Path(
    os.environ.get("SPORTLIFE_MEDIA_DIR")
    or (_default_media_root / "SportLife" / "media" / "exercises")
).expanduser().resolve()
VIDEO_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

# Ескі нұсқадағы бейнелерді тұрақты бумаға автоматты көшіру.
LEGACY_VIDEO_DIR = Path(app.static_folder) / "uploads" / "exercises"
LEGACY_VIDEO_DIR.mkdir(parents=True, exist_ok=True)
_legacy_dirs = [LEGACY_VIDEO_DIR]
if os.environ.get("SPORTLIFE_LEGACY_UPLOAD_DIR"):
    _legacy_dirs.append(Path(os.environ["SPORTLIFE_LEGACY_UPLOAD_DIR"]).expanduser())
_downloads = Path.home() / "Downloads"
_legacy_dirs.extend([
    _downloads / "SportLife" / "static" / "uploads" / "exercises",
    _downloads / "sportlife_work" / "static" / "uploads" / "exercises",
    _downloads / "SportLife_Updated_Video_Management" / "SportLife" / "static" / "uploads" / "exercises",
    _downloads / "SportLife_Updated_Water_Body_Calendar" / "SportLife" / "static" / "uploads" / "exercises",
    _downloads / "SportLife_Updated_Water_Body_Calendar(1)" / "SportLife" / "static" / "uploads" / "exercises",
])
for _legacy_dir in _legacy_dirs:
    if _legacy_dir.is_dir() and _legacy_dir.resolve() != VIDEO_UPLOAD_DIR:
        for _legacy_video in _legacy_dir.iterdir():
            if _legacy_video.is_file() and _legacy_video.suffix.lower() in ALLOWED_VIDEO_EXTENSIONS:
                _persistent_video = VIDEO_UPLOAD_DIR / _legacy_video.name
                if not _persistent_video.exists():
                    try:
                        shutil.copy2(_legacy_video, _persistent_video)
                    except OSError:
                        app.logger.exception("Ескі бейне файлын тұрақты бумаға көшіру мүмкін болмады")

def exercise_video_url(video_path):
    """PostgreSQL-дегі video_path мәнінен тұрақты медиа URL жасайды."""
    filename = Path(str(video_path).replace("\\", "/")).name
    return url_for("uploaded_exercise_video", filename=filename)

@app.get("/media/exercises/<path:filename>")
def uploaded_exercise_video(filename):
    safe_name = Path(filename).name
    if safe_name != filename or Path(safe_name).suffix.lower() not in ALLOWED_VIDEO_EXTENSIONS:
        abort(404)
    return send_from_directory(VIDEO_UPLOAD_DIR, safe_name, conditional=True)

ACTIVITY_FACTORS = {"low": 1.2, "light": 1.375, "moderate": 1.55, "high": 1.725, "very_high": 1.9}

def calculate_daily_calories(age, sex, height, weight, activity, goal):
    """Күндік энергия қажеттілігінің шамасын есептейді; кәмелетке толмағандарға өзгерту коэффициентін қоспайды."""
    bmr = 10 * weight + 6.25 * height - 5 * age + (5 if sex == "male" else -161)
    maintenance = round(bmr * ACTIVITY_FACTORS[activity])
    if age < 18:
        return maintenance
    return round(maintenance + (-250 if goal == "lose" else 250 if goal == "gain" else 0))

def validate_profile_data(data):
    try:
        age = int(data.get("age", ""))
        height = float(data.get("height_cm", ""))
        weight = float(data.get("weight_kg", ""))
    except (TypeError, ValueError):
        return None, "Жас, бой және салмақты санмен енгізіңіз."
    sex, activity, goal = data.get("sex"), data.get("activity"), data.get("fitness_goal")
    if not 13 <= age <= 100 or not 100 <= height <= 230 or not 30 <= weight <= 300:
        return None, "Жас, бой немесе салмақ рұқсат етілген аралықтан тыс."
    if sex not in ("female", "male") or activity not in ACTIVITY_FACTORS or goal not in ("lose", "maintain", "gain"):
        return None, "Жыныс, белсенділік немесе мақсат дұрыс таңдалмаған."
    return {"age": age, "height": height, "weight": weight, "sex": sex, "activity": activity, "goal": goal}, None


def db():
    if "db" not in g:
        database_url = os.environ.get("DATABASE_URL")
        if database_url:
            g.db = psycopg.connect(database_url, row_factory=dict_row, connect_timeout=5)
        else:
            g.db = psycopg.connect(
                host=os.environ.get("PGHOST", "localhost"),
                port=os.environ.get("PGPORT", "5432"),
                dbname=os.environ.get("PGDATABASE", "SportLife"),
                user=os.environ.get("PGUSER", "postgres"),
                password=os.environ.get("PGPASSWORD"),
                row_factory=dict_row,
                connect_timeout=5,
            )
    return g.db

def init_db():
    with app.app_context():
        with db() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS users (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                name VARCHAR(60) NOT NULL,
                email VARCHAR(120) UNIQUE NOT NULL,
                password TEXT NOT NULL,
                goal INTEGER NOT NULL DEFAULT 45,
                age INTEGER, sex VARCHAR(12), height_cm NUMERIC(5,1), weight_kg NUMERIC(5,1),
                activity VARCHAR(20) NOT NULL DEFAULT 'moderate', fitness_goal VARCHAR(20) NOT NULL DEFAULT 'maintain',
                daily_calories INTEGER, theme VARCHAR(10) NOT NULL DEFAULT 'dark'
            )""")
            for sql in [
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS age INTEGER",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS sex VARCHAR(12)",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS height_cm NUMERIC(5,1)",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS weight_kg NUMERIC(5,1)",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS activity VARCHAR(20) NOT NULL DEFAULT 'moderate'",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS fitness_goal VARCHAR(20) NOT NULL DEFAULT 'maintain'",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS daily_calories INTEGER",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS theme VARCHAR(10) NOT NULL DEFAULT 'dark'",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS water_goal_ml INTEGER NOT NULL DEFAULT 2000",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS role VARCHAR(20) NOT NULL DEFAULT 'user'",
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP"
            ]:
                c.execute(sql)
            c.execute("""CREATE TABLE IF NOT EXISTS workouts (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES users(id),
                title VARCHAR(80) NOT NULL, category VARCHAR(50) NOT NULL,
                day VARCHAR(10) NOT NULL, minutes INTEGER NOT NULL,
                done INTEGER NOT NULL DEFAULT 0
            )""")
            statements = [
            """CREATE TABLE IF NOT EXISTS body_logs (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                log_date DATE NOT NULL, weight NUMERIC(6,2), waist NUMERIC(6,2),
                chest NUMERIC(6,2), note VARCHAR(300), hip NUMERIC(6,2))""",
            "ALTER TABLE body_logs ADD COLUMN IF NOT EXISTS hip NUMERIC(6,2)",
            """CREATE TABLE IF NOT EXISTS nutrition_logs (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                log_date DATE NOT NULL, meal VARCHAR(80) NOT NULL,
                calories INTEGER NOT NULL DEFAULT 0, protein NUMERIC(7,2) NOT NULL DEFAULT 0,
                carbs NUMERIC(7,2) NOT NULL DEFAULT 0, fat NUMERIC(7,2) NOT NULL DEFAULT 0)""",
            """CREATE TABLE IF NOT EXISTS water_logs (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                log_date DATE NOT NULL, ml INTEGER NOT NULL CHECK(ml > 0))""",
            """CREATE TABLE IF NOT EXISTS recovery_logs (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                log_date DATE NOT NULL, sleep NUMERIC(4,1) NOT NULL,
                fatigue INTEGER NOT NULL, soreness INTEGER NOT NULL, note VARCHAR(300))""",
            """CREATE TABLE IF NOT EXISTS missions (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                mission_date DATE NOT NULL, title VARCHAR(120) NOT NULL,
                xp INTEGER NOT NULL DEFAULT 20, completed BOOLEAN NOT NULL DEFAULT FALSE,
                UNIQUE(user_id, mission_date, title))""",
            """CREATE TABLE IF NOT EXISTS challenges (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title VARCHAR(120) NOT NULL, target INTEGER NOT NULL,
                current INTEGER NOT NULL DEFAULT 0, unit VARCHAR(30) NOT NULL,
                deadline DATE, completed BOOLEAN NOT NULL DEFAULT FALSE)""",
            """CREATE TABLE IF NOT EXISTS posts (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                content VARCHAR(1000) NOT NULL, created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
            """CREATE TABLE IF NOT EXISTS post_likes (
                post_id BIGINT NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
                user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                PRIMARY KEY(post_id, user_id))""",
            """CREATE TABLE IF NOT EXISTS reminders (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title VARCHAR(120) NOT NULL, remind_at TIMESTAMP NOT NULL,
                active BOOLEAN NOT NULL DEFAULT TRUE)"""
            ]
            statements += [
            """CREATE TABLE IF NOT EXISTS workout_plans (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title VARCHAR(120) NOT NULL, created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
            """CREATE TABLE IF NOT EXISTS workout_plan_items (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                plan_id BIGINT NOT NULL REFERENCES workout_plans(id) ON DELETE CASCADE,
                exercise_key VARCHAR(40) NOT NULL, position INTEGER NOT NULL)""",
            "ALTER TABLE nutrition_logs ADD COLUMN IF NOT EXISTS food_key VARCHAR(40)",
            "ALTER TABLE nutrition_logs ADD COLUMN IF NOT EXISTS grams INTEGER NOT NULL DEFAULT 100"
            ]
            for sql in statements:
                c.execute(sql)
            c.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_sportlife_admin ON users ((role)) WHERE role='admin'")
            c.execute("""CREATE TABLE IF NOT EXISTS exercise_library (
                id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                name VARCHAR(120) NOT NULL,
                category VARCHAR(50) NOT NULL,
                level VARCHAR(20) NOT NULL DEFAULT 'beginner',
                description VARCHAR(700) NOT NULL,
                video_path VARCHAR(300) NOT NULL,
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""")
            admin_email = os.environ.get("SPORTLIFE_ADMIN_EMAIL", "").strip().lower()
            admin_password = os.environ.get("SPORTLIFE_ADMIN_PASSWORD", "")
            if admin_email and admin_password:
                if len(admin_password) < 12:
                    raise ValueError("Әкімші құпиясөзі кемінде 12 таңбадан тұруы керек.")
                existing = c.execute("SELECT id FROM users WHERE email=%s", (admin_email,)).fetchone()
                if existing:
                    c.execute("UPDATE users SET name='Әкімші', role='admin', password=%s WHERE id=%s",
                              (generate_password_hash(admin_password), existing["id"]))
                else:
                    c.execute("INSERT INTO users(name,email,password,role) VALUES('Әкімші',%s,%s,'admin')",
                               (admin_email, generate_password_hash(admin_password)))

@app.teardown_appcontext
def close_db(error):
    c = g.pop("db", None)
    if c:
        c.close()

@app.before_request
def load_user():
    if request.method == "POST":
        token = session.get("csrf", "")
        submitted_token = request.form.get("csrf", "") or request.headers.get("X-CSRF-Token", "")
        if not token or not secrets.compare_digest(token, submitted_token):
            abort(400)
    uid = session.get("user_id")
    g.user = db().execute("SELECT * FROM users WHERE id=%s", (uid,)).fetchone() if uid else None

@app.context_processor
def template_data():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(24)
    return dict(csrf=session["csrf"], today=date.today().isoformat(), categories=CATEGORIES)

def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not g.user:
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped

def admin_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if g.user.get("role") != "admin":
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def rows(sql, params=()):
    return db().execute(sql, params).fetchall()


def validate_workout_data(data):
    """HTML form және JSON API үшін ортақ дерек тексеру функциясы."""
    if not isinstance(data, dict):
        return None, "Жіберілген дерек объект болуы керек."
    title = str(data.get("title", "")).strip()
    category = str(data.get("category", "")).strip()
    raw_minutes = data.get("minutes")
    raw_day = data.get("day") or date.today().isoformat()
    try:
        minutes = int(raw_minutes)
        workout_day = date.fromisoformat(str(raw_day)).isoformat()
    except (TypeError, ValueError):
        return None, "Күн мен ұзақтықтың форматын тексеріңіз."
    if not 1 <= len(title) <= 80:
        return None, "Жаттығу атауы 1–80 таңба болуы керек."
    if category not in CATEGORIES:
        return None, "Жаттығу санаты дұрыс таңдалмаған."
    if not 1 <= minutes <= 600:
        return None, "Ұзақтық 1–600 минут аралығында болуы керек."
    return {"title": title, "category": category, "day": workout_day, "minutes": minutes}, None


@app.route("/api/workouts", methods=["GET", "POST"])
@login_required
def workouts_api():
    """Екінші дерек көзі: JSON сұранысы арқылы жаттығуды қабылдау және оқу."""
    if request.method == "GET":
        items = workout_list()
        return {"success": True, "count": len(items), "workouts": items}

    payload = request.get_json(silent=True)
    clean, error = validate_workout_data(payload)
    if error:
        return {"success": False, "error": error}, 400
    with db() as connection:
        saved = connection.execute(
            """INSERT INTO workouts(user_id,title,category,day,minutes)
               VALUES(%s,%s,%s,%s,%s) RETURNING id,title,category,day,minutes,done""",
            (g.user["id"], clean["title"], clean["category"], clean["day"], clean["minutes"]),
        ).fetchone()
    return {"success": True, "message": "Жаттығу сақталды.", "workout": saved}, 201

def add_mission():
    today = date.today()
    missions = [
        ("30 минут белсенділік", 30),
        ("Су ішуді бақыла: 5 стақан", 20),
        ("Созылуға 10 минут бөл", 20),
    ]
    with db() as c:
        for title, xp in missions:
            c.execute("""INSERT INTO missions(user_id,mission_date,title,xp)
                VALUES(%s,%s,%s,%s) ON CONFLICT(user_id,mission_date,title) DO NOTHING""",
                (g.user["id"], today, title, xp))

FOODS = {
    "oats": {"name":"Сұлы ботқасы (құрғақ)","kcal":389,"protein":16.9,"carbs":66.3,"fat":6.9},
    "egg": {"name":"Жұмыртқа", "kcal":143,"protein":12.6,"carbs":0.7,"fat":9.5},
    "chicken": {"name":"Тауық төс еті", "kcal":165,"protein":31,"carbs":0,"fat":3.6},
    "rice": {"name":"Піскен күріш", "kcal":130,"protein":2.7,"carbs":28,"fat":0.3},
    "buckwheat": {"name":"Піскен қарақұмық", "kcal":92,"protein":3.4,"carbs":19.9,"fat":0.6},
    "banana": {"name":"Банан", "kcal":89,"protein":1.1,"carbs":22.8,"fat":0.3},
    "apple": {"name":"Алма", "kcal":52,"protein":0.3,"carbs":13.8,"fat":0.2},
    "yogurt": {"name":"Табиғи йогурт", "kcal":63,"protein":5.3,"carbs":7,"fat":1.6},
    "cottage": {"name":"Сүзбе 5%", "kcal":121,"protein":17,"carbs":3,"fat":5},
    "salmon": {"name":"Албырт балығы", "kcal":208,"protein":20,"carbs":0,"fat":13},
    "potato": {"name":"Пісірілген картоп", "kcal":87,"protein":1.9,"carbs":20.1,"fat":0.1},
    "bread": {"name":"Бидай наны", "kcal":265,"protein":9,"carbs":49,"fat":3.2},
    "tomato": {"name":"Қызанақ", "kcal":18,"protein":0.9,"carbs":3.9,"fat":0.2},
    "cucumber": {"name":"Қияр", "kcal":15,"protein":0.7,"carbs":3.6,"fat":0.1},
    "almond": {"name":"Бадам", "kcal":579,"protein":21.2,"carbs":21.6,"fat":49.9},
    "milk": {"name":"Сүт 2.5%", "kcal":52,"protein":3,"carbs":4.7,"fat":2.5},
    "pasta": {"name":"Піскен макарон", "kcal":158,"protein":5.8,"carbs":30.9,"fat":0.9},
    "beans": {"name":"Піскен үрме бұршақ", "kcal":127,"protein":8.7,"carbs":22.8,"fat":0.5}
}
@app.route("/register", methods=["GET", "POST"])
@app.route("/login", methods=["GET", "POST"])
def login():
    registering = request.path == "/register"
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = db().execute("SELECT * FROM users WHERE email=%s", (email,)).fetchone()
        if registering:
            profile, profile_error = validate_profile_data(request.form)
            if not 1 <= len(name) <= 60 or "@" not in email or len(email) > 120 or not 8 <= len(password) <= 128:
                flash("Атыңызды, дұрыс электрондық поштаны және кемінде 8 таңбалы құпиясөзді енгізіңіз.")
            elif profile_error:
                flash(profile_error)
            else:
                calories = calculate_daily_calories(profile["age"], profile["sex"], profile["height"], profile["weight"], profile["activity"], profile["goal"])
                try:
                    with db() as c:
                        uid = c.execute("""INSERT INTO users(name,email,password,age,sex,height_cm,weight_kg,activity,fitness_goal,daily_calories,role)
                            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'user') RETURNING id""",
                            (name,email,generate_password_hash(password),profile["age"],profile["sex"],profile["height"],profile["weight"],profile["activity"],profile["goal"],calories)).fetchone()["id"]
                        c.execute("INSERT INTO body_logs(user_id,log_date,weight,note) VALUES(%s,%s,%s,%s)",
                                  (uid, date.today(), profile["weight"], "Тіркелу кезіндегі бастапқы салмақ"))
                except psycopg.errors.UniqueViolation:
                    flash("Бұл пошта тіркелген.")
                else:
                    session.clear(); session["user_id"] = uid
                    return redirect(url_for("home"))
        elif user and check_password_hash(user["password"], password):
            session.clear(); session["user_id"] = user["id"]
            return redirect(url_for("home"))
        else:
            flash("Пошта немесе құпиясөз қате.")
    return render_template("auth.html", registering=registering)

@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

def workout_list():
    return rows("SELECT * FROM workouts WHERE user_id=%s ORDER BY day DESC,id DESC", (g.user["id"],))


def filter_workouts(workouts, category="Барлығы", status="Барлығы", keyword=""):
    """Пайдаланушының жаттығуларын санат, күй және атауы бойынша сүзу."""
    if category != "Барлығы" and category not in CATEGORIES:
        category = "Барлығы"
    if status not in ("Барлығы", "Орындалды", "Орындалмады"):
        status = "Барлығы"
    keyword = (keyword or "").strip().casefold()
    result = []
    for workout in workouts:
        if category != "Барлығы" and workout["category"] != category:
            continue
        is_done = bool(workout["done"])
        if status == "Орындалды" and not is_done:
            continue
        if status == "Орындалмады" and is_done:
            continue
        if keyword and keyword not in workout["title"].casefold():
            continue
        result.append(workout)
    return result


def calculate_workout_statistics(workouts):
    total = len(workouts)
    completed = sum(1 for item in workouts if bool(item["done"]))
    minutes = sum(int(item["minutes"]) for item in workouts if bool(item["done"]))
    all_minutes = sum(int(item["minutes"]) for item in workouts)
    categories = {category: sum(1 for item in workouts if item["category"] == category)
                  for category in CATEGORIES}
    return {
        "total": total,
        "completed": completed,
        "not_completed": total - completed,
        "completed_minutes": minutes,
        "all_minutes": all_minutes,
        "completion_rate": round(completed * 100 / total, 1) if total else 0,
        "categories": categories,
    }


@app.get("/workout-filter")
@login_required
def workout_filter_page():
    category = request.args.get("category", "Барлығы")
    status = request.args.get("status", "Барлығы")
    keyword = request.args.get("q", "")[:80]
    all_workouts = workout_list()
    filtered = filter_workouts(all_workouts, category, status, keyword)
    return render_template("workout_filter.html", page="workout-filter", rows=filtered,
        selected_category=category if category in CATEGORIES or category == "Барлығы" else "Барлығы",
        selected_status=status if status in ("Барлығы", "Орындалды", "Орындалмады") else "Барлығы",
        keyword=keyword, total_count=len(all_workouts))


@app.get("/workout-progress")
@login_required
def workout_progress_page():
    all_workouts = workout_list()
    stats = calculate_workout_statistics(all_workouts)
    return render_template("workout_progress.html", page="workout-progress", stats=stats)

@app.get("/")
@app.get("/workouts")
@app.get("/stats")
@login_required
def home():
    page = request.path.strip("/") or "home"
    all_rows = workout_list()
    completed = [r for r in all_rows if r["done"]]
    today = date.today()
    daily = sum(r["minutes"] for r in completed if r["day"] == today.isoformat())
    days = [today - timedelta(days=i) for i in range(6,-1,-1)]
    week = [sum(r["minutes"] for r in completed if r["day"] == d.isoformat()) for d in days]
    return render_template("dashboard.html", page=page, rows=all_rows, daily=daily,
        completed=completed, days=days, week=week, peak=max(week+[1]),
        progress=min(100, round(100*daily/g.user["goal"])))

@app.post("/goal")
@login_required
def goal():
    minutes=request.form.get("minutes",type=int)
    if minutes and 1 <= minutes <= 600:
        with db() as c: c.execute("UPDATE users SET goal=%s WHERE id=%s",(minutes,g.user["id"]))
        flash("Күнделікті мақсат сақталды.")
    else: flash("Мақсатты 1–600 минут аралығында енгізіңіз.")
    return redirect(url_for("home"))

@app.post("/workout")
@app.post("/workout/<int:workout_id>")
@login_required
def save_workout(workout_id=None):
    clean, error = validate_workout_data(request.form)
    if error:
        flash(error)
    else:
        with db() as c:
            if workout_id is None:
                c.execute("INSERT INTO workouts(user_id,title,category,day,minutes) VALUES(%s,%s,%s,%s,%s)",
                          (g.user["id"], clean["title"], clean["category"], clean["day"], clean["minutes"]))
            else:
                res=c.execute("""UPDATE workouts SET title=%s,category=%s,day=%s,minutes=%s
                    WHERE id=%s AND user_id=%s""",(clean["title"], clean["category"], clean["day"], clean["minutes"],workout_id,g.user["id"]))
                if not res.rowcount: abort(404)
        flash("Жаттығу сақталды.")
    return redirect(url_for("home") if workout_id is None else url_for("home"))

@app.post("/workout/<int:workout_id>/<action>")
@login_required
def workout_action(workout_id, action):
    sql={"toggle":"UPDATE workouts SET done=1-done WHERE id=%s AND user_id=%s",
         "delete":"DELETE FROM workouts WHERE id=%s AND user_id=%s"}
    if action not in sql: abort(404)
    with db() as c:
        res=c.execute(sql[action],(workout_id,g.user["id"]))
        if not res.rowcount: abort(404)
    return redirect("/calendar" if request.form.get("return_to") == "calendar" else "/workouts")

@app.route("/body-tracker", methods=["GET", "POST"])
@app.route("/progress", methods=["GET","POST"])
@login_required
def progress_page():
    if request.method=="POST":
        weight_value = (request.form.get("weight") or "").strip()
        if not weight_value:
            flash("Салмақ өрісін толтырыңыз.")
            return redirect(url_for("progress_page"))
        try:
            weight=float(weight_value)
            if not 1 <= weight <= 500:
                raise ValueError
            waist=request.form.get("waist") or None
            chest=request.form.get("chest") or None
            hip=request.form.get("hip") or None
            with db() as c:
                c.execute("""INSERT INTO body_logs(user_id,log_date,weight,waist,chest,note,hip)
                    VALUES(%s,%s,%s,%s,%s,%s,%s)""",
                    (g.user["id"],date.fromisoformat(request.form["log_date"]),weight,waist,chest,
                     request.form.get("note","")[:300],hip))
            flash("Дене көрсеткіштері сақталды.")
        except (ValueError, KeyError):
            flash("Күн мен өлшемдерді тексеріңіз.")
        return redirect(url_for("progress_page"))
    logs=rows("SELECT * FROM body_logs WHERE user_id=%s ORDER BY log_date DESC,id DESC",(g.user["id"],))
    status = "Әзірге дерек жеткіліксіз. Өлшемдерді тұрақты енгізіп отыр."
    if len(logs) >= 2 and logs[0]["weight"] is not None and logs[1]["weight"] is not None:
        delta = float(logs[0]["weight"] - logs[1]["weight"])
        if abs(delta) < 0.2:
            status = "Ілгерілеу тұрақты. Кішкентай қадамдар да маңызды!"
        elif (g.user.get("fitness_goal") == "lose" and delta < 0) or (g.user.get("fitness_goal") == "gain" and delta > 0):
            status = "Жағдай жақсы: көрсеткіштер мақсатыңа сай өзгеріп келеді."
        else:
            status = "Прогресс әзірге баяу. Нәтижені бірнеше апта бойынша бағала."
    return render_template("feature.html", page="progress", logs=logs, progress_status=status)

@app.route("/nutrition", methods=["GET","POST"])
@login_required
def nutrition_page():
    if request.method == "POST":
        try:
            food_key = request.form.get("food_key", "")
            grams = int(request.form.get("grams", 100))
            if food_key not in FOODS or not 1 <= grams <= 2000:
                raise ValueError()
            food = FOODS[food_key]
            factor = grams / 100
            calories = round(food["kcal"] * factor)
            protein, carbs, fat = (round(food[k] * factor, 1) for k in ("protein", "carbs", "fat"))
            log_day = date.fromisoformat(request.form.get("log_date", date.today().isoformat()))
            meal = f"{food['name']} · {grams} г"
            with db() as c:
                c.execute("""INSERT INTO nutrition_logs(user_id,log_date,meal,calories,protein,carbs,fat,food_key,grams)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (g.user["id"], log_day, meal, calories, protein, carbs, fat, food_key, grams))
            flash(f"{calories} ккал есептеліп, күнделікке қосылды.")
        except (ValueError, TypeError):
            flash("Тағамның күнін, түрін және грамын дұрыс енгізіңіз.")
        return redirect(url_for("nutrition_page"))
    logs = rows("SELECT * FROM nutrition_logs WHERE user_id=%s ORDER BY log_date DESC,id DESC", (g.user["id"],))
    today_totals = rows("""SELECT COALESCE(SUM(calories),0) AS kcal, COALESCE(SUM(protein),0) AS protein,
        COALESCE(SUM(carbs),0) AS carbs, COALESCE(SUM(fat),0) AS fat FROM nutrition_logs
        WHERE user_id=%s AND log_date=%s""", (g.user["id"], date.today()))[0]
    today_water = rows("SELECT COALESCE(SUM(ml),0) AS ml FROM water_logs WHERE user_id=%s AND log_date=%s", (g.user["id"], date.today()))[0]["ml"]
    target = g.user.get("daily_calories") or 0
    percent = min(100, round(today_totals["kcal"] * 100 / target)) if target else 0
    return render_template("feature.html", page="nutrition", logs=logs, foods=FOODS,
        today_totals=today_totals, today_water=today_water, calorie_target=target, calorie_percent=percent)

@app.route("/water-tracker", methods=["GET", "POST"])
@login_required
def water_tracker_page():
    if request.method == "POST":
        action = request.form.get("action", "add")
        if action == "goal":
            goal = request.form.get("goal_ml", type=int)
            if goal and 250 <= goal <= 6000:
                with db() as c:
                    c.execute("UPDATE users SET water_goal_ml=%s WHERE id=%s", (goal, g.user["id"]))
                flash("Су ішу мақсаты сақталды.")
            else:
                flash("Мақсатты 250–6000 мл аралығында енгізіңіз.")
        else:
            ml = request.form.get("ml", type=int)
            if ml and 1 <= ml <= 3000:
                with db() as c:
                    c.execute("INSERT INTO water_logs(user_id,log_date,ml) VALUES(%s,%s,%s)", (g.user["id"], date.today(), ml))
                flash(f"{ml} мл су күнделікке қосылды.")
            else:
                flash("Су мөлшерін 1–3000 мл аралығында енгізіңіз.")
        return redirect(url_for("water_tracker_page"))
    today_total = rows("SELECT COALESCE(SUM(ml),0) AS ml FROM water_logs WHERE user_id=%s AND log_date=%s", (g.user["id"], date.today()))[0]["ml"]
    goal = g.user.get("water_goal_ml") or 2000
    history = rows("SELECT log_date, SUM(ml) AS ml FROM water_logs WHERE user_id=%s AND log_date >= %s GROUP BY log_date ORDER BY log_date DESC", (g.user["id"], date.today()-timedelta(days=6)))
    percent = min(100, round(today_total * 100 / goal)) if goal else 0
    return render_template("feature.html", page="water", water_total=today_total, water_goal=goal, water_percent=percent, water_history=history)

@app.post("/water")
@login_required
def add_water():
    ml=request.form.get("ml",type=int)
    if ml and 1<=ml<=3000:
        with db() as c: c.execute("INSERT INTO water_logs(user_id,log_date,ml) VALUES(%s,%s,%s)",(g.user["id"],date.today(),ml))
        flash("Су мөлшері қосылды.")
    else: flash("Су мөлшерін 1–3000 мл аралығында енгізіңіз.")
    return redirect(url_for("water_tracker_page"))

@app.get("/calendar")
@login_required
def workout_calendar_page():
    today = date.today()
    try:
        year = int(request.args.get("year", today.year))
        month = int(request.args.get("month", today.month))
        if not 1 <= month <= 12 or not 2000 <= year <= 2100:
            raise ValueError
    except (TypeError, ValueError):
        year, month = today.year, today.month
    cal = month_calendar.Calendar(firstweekday=0)
    weeks = cal.monthdatescalendar(year, month)
    start = weeks[0][0].isoformat()
    end = weeks[-1][-1].isoformat()
    month_workouts = rows("SELECT * FROM workouts WHERE user_id=%s AND day >= %s AND day <= %s ORDER BY day, id", (g.user["id"], start, end))
    by_day = {}
    for workout in month_workouts:
        by_day.setdefault(workout["day"], []).append(workout)
    prev_month = (date(year, month, 1) - timedelta(days=1))
    next_month = (date(year, month, 28) + timedelta(days=4)).replace(day=1)
    return render_template("feature.html", page="calendar", weeks=weeks, by_day=by_day, selected_year=year, selected_month=month, prev_month=prev_month, next_month=next_month, month_workouts=month_workouts, today_date=today)

@app.route("/recovery",methods=["GET","POST"])
@login_required
def recovery_page():
    if request.method=="POST":
        try:
            sleep=float(request.form["sleep"]); fatigue=int(request.form["fatigue"]); soreness=int(request.form["soreness"])
            if not 0<=sleep<=24 or not 1<=fatigue<=10 or not 1<=soreness<=10: raise ValueError()
            with db() as c:
                c.execute("""INSERT INTO recovery_logs(user_id,log_date,sleep,fatigue,soreness,note)
                    VALUES(%s,%s,%s,%s,%s,%s)""",(g.user["id"],date.fromisoformat(request.form["log_date"]),sleep,fatigue,soreness,request.form.get("note","")[:300]))
            flash("Қалпына келу деректері сақталды.")
        except (ValueError,KeyError): flash("Деректерді тексеріңіз.")
        return redirect(url_for("recovery_page"))
    logs=rows("SELECT * FROM recovery_logs WHERE user_id=%s ORDER BY log_date DESC,id DESC",(g.user["id"],))
    return render_template("feature.html",page="recovery",logs=logs)

@app.get("/missions")
@app.get("/challenges")
@app.get("/community")
@app.get("/scanner")
@login_required
def retired_pages():
    flash("Бұл бөлім жаңартылған нұсқада қолжетімсіз.")
    return redirect(url_for("home"))

@app.route("/reminders",methods=["GET","POST"])
@login_required
def reminders_page():
    if request.method=="POST":
        title=request.form.get("title","").strip()
        when=request.form.get("remind_at","")
        try:
            dt=datetime.fromisoformat(when)
            if not title or len(title)>120: raise ValueError()
            with db() as c: c.execute("INSERT INTO reminders(user_id,title,remind_at) VALUES(%s,%s,%s)",(g.user["id"],title,dt))
            flash("Еске салғыш сақталды.")
        except ValueError: flash("Еске салғыш деректерін тексеріңіз.")
        return redirect(url_for("reminders_page"))
    logs=rows("SELECT * FROM reminders WHERE user_id=%s ORDER BY remind_at DESC",(g.user["id"],))
    return render_template("feature.html",page="reminders",logs=logs)

@app.get("/coach")
@login_required
def coach_page():
    today=date.today()
    week_start=(today-timedelta(days=6)).isoformat()
    total=rows("SELECT COUNT(*) AS n,COALESCE(SUM(minutes),0) AS mins FROM workouts WHERE user_id=%s AND done=1 AND day >= %s",(g.user["id"],week_start))[0]
    latest_recovery=rows("SELECT * FROM recovery_logs WHERE user_id=%s ORDER BY log_date DESC,id DESC LIMIT 1",(g.user["id"],))
    today_food=rows("SELECT COALESCE(SUM(calories),0) AS kcal,COALESCE(SUM(protein),0) AS protein FROM nutrition_logs WHERE user_id=%s AND log_date=%s",(g.user["id"],today))[0]
    today_water=rows("SELECT COALESCE(SUM(ml),0) AS ml FROM water_logs WHERE user_id=%s AND log_date=%s",(g.user["id"],today))[0]["ml"]
    advice=[]
    if latest_recovery and (float(latest_recovery[0]["sleep"])<6.5 or latest_recovery[0]["fatigue"]>=7 or latest_recovery[0]["soreness"]>=8):
        advice.append("Қалпына келу басым: соңғы жазбада ұйқы аз немесе шаршау жоғары. Бүгін жеңіл серуен мен созылуды таңда, қарқынды жаттығуды кейінге қалдыр.")
    else:
        advice.append("Қалпына келу деректері бойынша айқын қауіп белгісі жоқ. Қыздырудан баста және техникаға басымдық бер.")
    if total["n"]<3: advice.append(f"Осы 7 күнде {total['n']} жаттығу орындалған. Егер кестеңе сай келсе, аптасына 3 жеңіл/орташа сессияға біртіндеп жақында.")
    else: advice.append(f"Жақсы қарқын: осы 7 күнде {total['n']} жаттығу және {total['mins']} минут тіркелген.")
    if today_food["kcal"]==0: advice.append("Бүгін тамақ жазбасы жоқ. Тамақтану бөлімінде жеген тағамыңды және граммын енгіз - калория мен БЖУ автоматты есептеледі.")
    if today_water<1500: advice.append(f"Су журналы: {today_water} мл. Күні бойы су ішуді бөліп жоспарла; жеке қажеттілік дене салмағы мен жағдайға байланысты.")
    return render_template("feature.html",page="coach",coach_total=total,advice=advice,today_food=today_food,today_water=today_water,recovery=latest_recovery[0] if latest_recovery else None)

def exercise_recommendation(exercise, goal, level):
    """Мақсат пен деңгейге қарай қауіпсіз бастапқы жиын/қайталау ұсынысы."""
    name = exercise["name"].casefold()
    if "планка" in name or "plank" in name:
        durations = {"beginner": "20–30 секунд", "intermediate": "30–45 секунд", "advanced": "45–60 секунд"}
        return {"sets": 2 if level == "beginner" else 3, "reps": durations[level], "is_plank": True}
    if exercise["category"] == "Кардио":
        return {"sets": 1, "reps": "5–15 минут", "is_plank": False}
    if goal == "gain":
        return {"sets": 4 if level == "advanced" else 3, "reps": "8–12 рет", "is_plank": False}
    if goal == "lose":
        return {"sets": 3, "reps": "12–15 рет", "is_plank": False}
    return {"sets": 3 if level != "beginner" else 2, "reps": "10–12 рет", "is_plank": False}


@app.route("/generator", methods=["GET", "POST"])
@login_required
def generator_page():
    plan = None
    selected_category = request.form.get("category", "Барлығы")
    selected_level = request.form.get("level", "beginner")
    if selected_category not in ["Барлығы", *CATEGORIES]:
        selected_category = "Барлығы"
    if selected_level not in ("beginner", "intermediate", "advanced"):
        selected_level = "beginner"
    if request.method == "POST":
        mins = max(10, min(120, request.form.get("minutes", type=int) or 30))
        goal = request.form.get("fitness_goal", g.user.get("fitness_goal") or "maintain")
        if goal not in ("gain", "lose", "maintain"):
            goal = g.user.get("fitness_goal") or "maintain"
        query = "SELECT * FROM exercise_library WHERE level=%s"
        params = [selected_level]
        if selected_category != "Барлығы":
            query += " AND category=%s"
            params.append(selected_category)
        all_exercises = rows(query + " ORDER BY created_at DESC,id DESC", tuple(params))
        if not all_exercises:
            flash("Таңдалған санат пен деңгейге сәйкес видео табылмады. Басқа сүзгіні таңда немесе әкімшіге хабарлас.")
        else:
            plan, remaining = [], mins
            for exercise in all_exercises:
                if remaining <= 0:
                    break
                item = dict(exercise)
                item.update(exercise_recommendation(item, goal, selected_level))
                if item.get("is_plank"):
                    item["plan_minutes"] = min(2, remaining)
                else:
                    item["plan_minutes"] = min(12 if exercise["category"] != "Кардио" else 15, remaining)
                item["video_url"] = exercise_video_url(exercise["video_path"])
                plan.append(item)
                remaining -= item["plan_minutes"]
            if remaining > 0 and plan and not plan[-1].get("is_plank"):
                plan[-1]["plan_minutes"] += remaining
            session["generated_plan"] = [{"id": e["id"], "minutes": e["plan_minutes"], "sets": e["sets"], "reps": e["reps"]} for e in plan]
            session["generated_title"] = {"gain":"Бұлшықет массасын арттыру жоспары", "lose":"Белсенділік және төзімділік жоспары", "maintain":"Дене қалпын сақтау жоспары"}.get(goal, "Жаттығу жоспары")
    return render_template("feature.html", page="generator", plan=plan, categories=CATEGORIES,
                           selected_category=selected_category, selected_level=selected_level)


@app.post("/generator/start")
@login_required
def start_generated_plan():
    generated = session.pop("generated_plan", [])
    title = session.pop("generated_title", "Жаттығу жоспары")
    if not generated:
        flash("Алдымен жаттығу жоспарын жаса.")
        return redirect(url_for("generator_page"))
    ids = [int(item["id"]) for item in generated]
    existing = rows("SELECT id FROM exercise_library WHERE id = ANY(%s)", (ids,))
    if len(existing) != len(set(ids)):
        flash("Жоспардағы кейбір жаттығулар кітапханада жоқ. Жоспарды қайта жаса.")
        return redirect(url_for("generator_page"))
    minutes = sum(int(item.get("minutes", 1)) for item in generated)
    with db() as c:
        c.execute("INSERT INTO workouts(user_id,title,category,day,minutes) VALUES(%s,%s,%s,%s,%s)",
                  (g.user["id"], title, "Күш жаттығуы", date.today().isoformat(), minutes))
        plan_id = c.execute("INSERT INTO workout_plans(user_id,title) VALUES(%s,%s) RETURNING id",
                            (g.user["id"], title)).fetchone()["id"]
        for position, item in enumerate(generated):
            c.execute("INSERT INTO workout_plan_items(plan_id,exercise_key,position) VALUES(%s,%s,%s)",
                      (plan_id, str(item["id"]), position))
    flash("Жаттығу жоспары күнделікке және жеке жоспарларыңа сақталды.")
    return redirect(url_for("home"))


@app.get("/library")
@login_required
def library_page():
    exercises = rows("SELECT * FROM exercise_library ORDER BY created_at DESC,id DESC")
    for exercise in exercises:
        exercise["video_url"] = exercise_video_url(exercise["video_path"])
    return render_template("feature.html", page="library", exercises=exercises)


@app.get("/admin")
@admin_required
def admin_page():
    users = rows("SELECT id,name,email,role FROM users ORDER BY id DESC")
    exercises = rows("SELECT * FROM exercise_library ORDER BY created_at DESC,id DESC")
    return render_template("admin.html", users=users, exercises=exercises)


def validate_uploaded_video(video):
    """Қосымша берілген бейне файлын тексеріп, қауіпсіз жолға сақтайды."""
    if not video or not video.filename:
        return None, None
    extension = Path(video.filename.replace("\\", "/")).suffix.lower()
    if extension not in ALLOWED_VIDEO_EXTENSIONS:
        raise ValueError("Файл пішімі жарамсыз. MP4, WEBM немесе MOV бейнесін таңдаңыз.")
    signature = video.stream.read(16)
    video.stream.seek(0)
    is_webm = signature.startswith(bytes.fromhex("1A45DFA3"))
    is_mp4_or_mov = b"ftyp" in signature[4:12]
    if not (is_webm if extension == ".webm" else is_mp4_or_mov):
        raise ValueError("Таңдалған файл бейне ретінде танылмады. Басқа файл таңдаңыз.")
    filename = f"{uuid4().hex}{extension}"
    destination = VIDEO_UPLOAD_DIR / filename
    video.save(destination)
    return f"uploads/exercises/{filename}", destination


def validate_exercise_form(form):
    name = form.get("name", "").strip()
    category = form.get("category", "")
    level = form.get("level", "beginner")
    description = form.get("description", "").strip()
    if not name or len(name) > 120 or category not in CATEGORIES or level not in ("beginner", "intermediate", "advanced") or not description or len(description) > 700:
        raise ValueError("Жаттығу атауын, санатын, деңгейін және сипаттамасын дұрыс толтырыңыз.")
    return name, category, level, description


@app.post("/admin/exercises")
@admin_required
def admin_add_exercise():
    try:
        name, category, level, description = validate_exercise_form(request.form)
        video_path, destination = validate_uploaded_video(request.files.get("video"))
        if not video_path:
            flash("Жүктеу үшін бейне файлын таңдаңыз.")
            return redirect(url_for("admin_page"))
        with db() as c:
            c.execute("INSERT INTO exercise_library(name,category,level,description,video_path) VALUES(%s,%s,%s,%s,%s)",
                      (name, category, level, description, video_path))
    except ValueError as error:
        flash(str(error))
        return redirect(url_for("admin_page"))
    except (psycopg.Error, OSError):
        if 'destination' in locals() and destination:
            destination.unlink(missing_ok=True)
        app.logger.exception("Жаттығу бейнесін сақтау қатесі")
        flash("Бейне сақталмады. Дерекқорға қосылуды және файлға жазу рұқсатын тексеріңіз.")
        return redirect(url_for("admin_page"))
    flash("Жаттығу бейнесі сәтті қосылды.")
    return redirect(url_for("admin_page"))


@app.post("/admin/exercises/<int:exercise_id>/edit")
@admin_required
def admin_edit_exercise(exercise_id):
    old = db().execute("SELECT * FROM exercise_library WHERE id=%s", (exercise_id,)).fetchone()
    if not old:
        abort(404)
    new_path = None
    destination = None
    try:
        name, category, level, description = validate_exercise_form(request.form)
        new_path, destination = validate_uploaded_video(request.files.get("video"))
        with db() as c:
            c.execute("""UPDATE exercise_library SET name=%s,category=%s,level=%s,description=%s,
                       video_path=%s WHERE id=%s""",
                      (name, category, level, description, new_path or old["video_path"], exercise_id))
    except ValueError as error:
        flash(str(error))
        return redirect(url_for("admin_page"))
    except (psycopg.Error, OSError):
        if destination:
            destination.unlink(missing_ok=True)
        app.logger.exception("Жаттығу бейнесін өңдеу қатесі")
        flash("Өзгерістер сақталмады. Қайта көріңіз.")
        return redirect(url_for("admin_page"))
    if new_path:
        old_path = VIDEO_UPLOAD_DIR / Path(str(old["video_path"]).replace("\\", "/")).name
        if old_path.parent == VIDEO_UPLOAD_DIR and old_path.exists():
            old_path.unlink()
    flash("Жаттығу бейнесі жаңартылды.")
    return redirect(url_for("admin_page"))


@app.post("/admin/exercises/<int:exercise_id>/delete")
@admin_required
def admin_delete_exercise(exercise_id):
    exercise = db().execute("SELECT * FROM exercise_library WHERE id=%s", (exercise_id,)).fetchone()
    if not exercise:
        abort(404)
    with db() as c:
        c.execute("DELETE FROM exercise_library WHERE id=%s", (exercise_id,))
    safe_path = VIDEO_UPLOAD_DIR / Path(str(exercise["video_path"]).replace("\\", "/")).name
    if safe_path.parent == VIDEO_UPLOAD_DIR and safe_path.exists():
        safe_path.unlink()
    flash("Жаттығу бейнесі кітапханадан жойылды.")
    return redirect(url_for("admin_page"))


@app.post("/library/save")
@login_required
def save_library_plan():
    selected = [int(x) for x in request.form.getlist("exercise_ids") if x.isdigit()]
    title = request.form.get("title", "Менің жаттығуым").strip()[:120] or "Менің жаттығуым"
    valid = rows("SELECT id FROM exercise_library WHERE id = ANY(%s)", (selected,))
    if not valid:
        flash("Жоспарға кемінде бір жаттығу таңда.")
        return redirect(url_for("library_page"))
    with db() as c:
        pid = c.execute("INSERT INTO workout_plans(user_id,title) VALUES(%s,%s) RETURNING id", (g.user["id"],title)).fetchone()["id"]
        for index, exercise in enumerate(valid):
            c.execute("INSERT INTO workout_plan_items(plan_id,exercise_key,position) VALUES(%s,%s,%s)", (pid,str(exercise["id"]),index))
    flash("Жаттығу жоспары сақталды.")
    return redirect(url_for("my_plan_page"))


@app.get("/my-plan")
@login_required
def my_plan_page():
    plans=rows("SELECT * FROM workout_plans WHERE user_id=%s ORDER BY created_at DESC,id DESC",(g.user["id"],))
    for plan in plans:
        keys=rows("SELECT exercise_key FROM workout_plan_items WHERE plan_id=%s ORDER BY position",(plan["id"],))
        plan["exercises"] = rows("""SELECT e.* FROM workout_plan_items i
            JOIN exercise_library e ON e.id::text=i.exercise_key
            WHERE i.plan_id=%s ORDER BY i.position""", (plan["id"],))
    return render_template("feature.html",page="my-plan",plans=plans)

@app.post("/my-plan/<int:plan_id>/start")
@login_required
def start_plan(plan_id):
    plan=rows("SELECT * FROM workout_plans WHERE id=%s AND user_id=%s",(plan_id,g.user["id"]))
    if not plan: abort(404)
    items=rows("SELECT exercise_key FROM workout_plan_items WHERE plan_id=%s ORDER BY position",(plan_id,))
    selected = rows("""SELECT e.* FROM workout_plan_items i
        JOIN exercise_library e ON e.id::text=i.exercise_key
        WHERE i.plan_id=%s ORDER BY i.position""", (plan_id,))
    if not selected:
        flash("Бұл жоспарда қолжетімді жаттығулар қалмаған. Жаңа жоспар жаса.")
        return redirect(url_for("my_plan_page"))
    total_minutes=max(1, len(selected) * 10)
    with db() as c:
        c.execute("INSERT INTO workouts(user_id,title,category,day,minutes) VALUES(%s,%s,%s,%s,%s)",(g.user["id"],plan[0]["title"],"Басқа",date.today().isoformat(),max(1,total_minutes)))
    flash("Жоспар жаттығу күнделігіне қосылды. Оны орындаған соң белгіле.")
    return redirect(url_for("home"))


@app.route("/settings", methods=["GET", "POST"])
@login_required
def settings_page():
    if request.method == "POST":
        try:
            profile, profile_error = validate_profile_data(request.form)
            if profile_error:
                raise ValueError(profile_error)
            age, height, weight = profile["age"], profile["height"], profile["weight"]
            sex, activity, goal = profile["sex"], profile["activity"], profile["goal"]
            theme = request.form.get("theme", "dark")
            if theme not in ("dark", "light"):
                raise ValueError("Тақырып дұрыс таңдалмаған.")
            target = calculate_daily_calories(age, sex, height, weight, activity, goal)
            if age < 18:
                flash("18 жасқа толмағандарға салмақты азайту/қосу үшін калория тапшылығы немесе артықшылығы есептелмейді.")
            with db() as c:
                c.execute("""UPDATE users SET age=%s,sex=%s,height_cm=%s,weight_kg=%s,activity=%s,
                    fitness_goal=%s,daily_calories=%s,theme=%s WHERE id=%s""",
                    (age,sex,height,weight,activity,goal,target,theme,g.user["id"]))
            flash(f"Профиль сақталды. Күндік бағдар: {target} ккал.")
        except (ValueError, KeyError, TypeError) as error:
            flash(str(error) or "Мәліметтерді дұрыс толтырыңыз.")
        return redirect(url_for("settings_page"))
    return render_template("feature.html", page="settings")

@app.errorhandler(400)
def bad_request(error):
    return ("Сұрау дұрыс емес немесе қауіпсіздік кодының мерзімі аяқталды. Бетті жаңартып, қайта жіберіңіз.", 400)

@app.errorhandler(403)
def forbidden(error):
    return ("Бұл әрекетті орындауға рұқсатыңыз жоқ.", 403)

@app.errorhandler(404)
def not_found(error):
    return ("Сұралған бет немесе файл табылмады.", 404)

@app.errorhandler(413)
def upload_too_large(error):
    return ("Файл тым үлкен. 100 МБ-тан аспайтын бейне таңдаңыз.", 413)

@app.errorhandler(500)
def internal_error(error):
    app.logger.exception("Ішкі сервер қатесі")
    return ("Серверде қате пайда болды. Әрекетті қайталап көріңіз. Қате қайталанса, әкімшіге хабарласыңыз.", 500)

@app.errorhandler(psycopg.OperationalError)
def database_unavailable(error):
    app.logger.error("PostgreSQL қосылым қатесі: %s", error)
    return ("PostgreSQL деректер базасына қосылу мүмкін болмады. "
            "PGHOST, PGPORT, PGDATABASE, PGUSER және PGPASSWORD мәндерін тексеріңіз.", 503)


init_db()

if __name__ == "__main__":
    app.run(debug=False)