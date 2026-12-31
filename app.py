"""Web application: jobs, skills, resume upload, gap analysis, courses, progress and optional accounts."""
import json
import os
import random
import secrets
import sqlite3
from datetime import date, datetime, timedelta

import click
from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for
from markupsafe import Markup, escape
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

import db as database
import study
from admin import admin
from analysis import LEVELS, RANK, SKILLS, canonical, closest_jobs, extract_skills, gap, recommend, resume_text
from db import db, log, row, rows
from forms import Invalid, email_field, field, skill_rows
from guide import GUIDE
from quiz import PASS, QUIZ

STATUSES = ("Recommended", "In progress", "Completed")
# Someone who has only looked around. Their first action turns them into a guest with a row of their own.
VISITOR = {"user_id": 0, "name": "", "email": "", "education": "", "career_interest": "", "is_admin": 0, "is_guest": 1}

database.init()


def secret_key():
    file = database.PATH.parent / "secret_key"
    if not file.exists():
        file.write_bytes(secrets.token_bytes(32))
    return file.read_bytes()


app = Flask(__name__)
app.config.update(
    SECRET_KEY=secret_key(),
    MAX_CONTENT_LENGTH=5 * 1024 * 1024,
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),  # guests only; accounts log out with the browser
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("HTTPS") == "1",  # set when served over HTTPS
)
if app.config["SESSION_COOKIE_SECURE"]:  # HTTPS comes from a proxy in front, which says who the visitor is in a header
    app.wsgi_app = ProxyFix(app.wsgi_app)
app.register_blueprint(admin)
app.teardown_appcontext(database.close)


@app.template_global()
def csrf():
    token = session.setdefault("csrf", secrets.token_urlsafe(32))
    return Markup('<input type="hidden" name="csrf" value="{}">').format(token)


app.jinja_env.globals.update(LEVELS=LEVELS, GUIDE=GUIDE)


@app.template_filter()
def code(text):
    """Set the parts in `backticks` as code, and hang a quote mark that starts the line."""
    parts = [Markup("<code>{}</code>").format(part) if number % 2 else escape(part)
             for number, part in enumerate(text.split("`"))]
    if text.startswith('"'):
        parts[0] = Markup('<span class="hang">"</span>') + escape(text.split("`")[0][1:])
    return Markup("").join(parts)


app.jinja_env.filters["when"] = lambda text: f"{datetime.fromisoformat(text):%d %b %Y, %H:%M}"
app.jinja_env.filters["day"] = lambda day: f"{day.day} {day:%b}"


# --- Every request -------------------------------------------------------

@app.before_request
def guard():
    """Anyone can use the site. Every POST needs a CSRF token, and admin pages need an admin."""
    user_id = session.get("user_id")
    g.user = row("SELECT * FROM users WHERE user_id = ?", user_id) if user_id else None
    g.user = g.user or VISITOR
    if request.method == "POST":
        expected = session.get("csrf")
        if not expected or not secrets.compare_digest(request.form.get("csrf", "").encode(), expected.encode()):
            abort(400, "This page had expired. Go back, reload it and try again.")
    if request.blueprint == "admin" and not g.user["is_admin"]:
        if g.user["is_guest"]:
            return redirect(url_for("login"))
        abort(403, "Only administrators can open this page.")
    if request.method == "POST" and g.user is VISITOR and request.endpoint not in (None, "login", "register", "logout"):
        g.user = new_guest()


def new_guest():
    """Give someone without an account a temporary row, so every feature works for them too."""
    with db():
        user_id = db().execute("INSERT INTO users (name, email, password, is_guest) VALUES ('', ?, '', 1)",
                               (f"guest:{secrets.token_hex(8)}",)).lastrowid
    session["user_id"], session.permanent = user_id, True
    return row("SELECT * FROM users WHERE user_id = ?", user_id)


@app.after_request
def headers(response):
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    response.headers["X-Content-Type-Options"] = "nosniff"
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    return response


@app.errorhandler(HTTPException)
def http_error(error):
    message = {404: "The link may be old or mistyped.", 413: "That file is over 5 MB. Upload a smaller one."}
    return render_template("error.html", error=error, message=message.get(error.code, error.description)), error.code


# --- Shared queries ------------------------------------------------------

def user_skills():
    return rows("SELECT * FROM skills WHERE user_id = ? ORDER BY skill_name", g.user["user_id"])


def job_roles():
    return rows("SELECT * FROM job_roles ORDER BY role_name")


def known_skills():
    """The predefined list: built-in skills plus any an admin has used."""
    added = rows("SELECT skill_name FROM role_skills UNION SELECT skill_covered FROM courses")
    return sorted({*SKILLS, *(canonical(r[0]) for r in added)}, key=str.casefold)


def latest_analysis():
    found = row("SELECT * FROM analyses JOIN job_roles USING (role_id) WHERE user_id = ?"
                " ORDER BY analysis_id DESC LIMIT 1", g.user["user_id"])
    return {**found, "skills": json.loads(found["result"])} if found else None


def my_courses(where, *args):
    return rows("SELECT * FROM recommendations JOIN courses USING (course_id) WHERE user_id = ? AND "
                + where + " ORDER BY recommendation_id", g.user["user_id"], *args)


@app.template_global()
def quizzed(name):
    """The highest level (1 to 3) of a skill that the user has passed the quiz for, or 0."""
    if "quizzed" not in g:
        g.quizzed = {s["skill_name"].casefold(): s["quizzed"] for s in user_skills()}
    return g.quizzed.get(name.casefold(), 0)


def save_skills(pairs, source):
    db().executemany(
        "INSERT INTO skills (user_id, skill_name, skill_level, source) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (user_id, skill_name) DO UPDATE SET skill_level = excluded.skill_level, source = excluded.source",
        [(g.user["user_id"], name, level, source) for name, level in pairs])


def role_skills():
    """{role_id: {skill: level needed}}, most important skill first."""
    required = {}
    for r in rows("SELECT * FROM role_skills ORDER BY rowid"):
        required.setdefault(r["role_id"], {})[r["skill_name"]] = r["required_level"]
    return required


def analyse(role_id, milestone=True):
    """Compare the user's skills with a role, then store the result and its courses.

    A milestone adds a line to the user's history. Other changes update the latest one.
    Call inside `with db():`.
    """
    user_id = g.user["user_id"]
    score, result = gap({s["skill_name"]: s["skill_level"] for s in user_skills()}, role_skills()[role_id])
    completed = {c["course_id"] for c in my_courses("status = 'Completed'")}
    picks = recommend(result, rows("SELECT * FROM courses"), completed)
    latest, result = latest_analysis(), json.dumps(result)
    if latest and latest["role_id"] == role_id and (not milestone or latest["result"] == result):
        db().execute("UPDATE analyses SET score = ?, result = ? WHERE analysis_id = ?",
                     (score, result, latest["analysis_id"]))
    else:
        db().execute("INSERT INTO analyses (user_id, role_id, score, result) VALUES (?, ?, ?, ?)",
                     (user_id, role_id, score, result))
    db().execute("UPDATE recommendations SET is_current = 0 WHERE user_id = ?", (user_id,))
    db().executemany(
        "INSERT INTO recommendations (user_id, course_id, missing_skill) VALUES (?, ?, ?)"
        " ON CONFLICT (user_id, course_id) DO UPDATE SET is_current = 1, missing_skill = excluded.missing_skill",
        [(user_id, course["course_id"], skill) for course, skill in picks])


def refresh(milestone=False):
    """Bring the saved analysis up to date after the user's skills or courses change. Call inside `with db():`."""
    if latest := latest_analysis():
        analyse(latest["role_id"], milestone)


def course_plan(latest):
    """[(gap, its courses)] for each skill the user still needs, in bridge order."""
    by_skill = {}
    for course in my_courses("(status = 'In progress' OR status = 'Recommended' AND is_current)"):
        by_skill.setdefault(course["missing_skill"].lower(), []).append(course)
    return [(s, by_skill.get(s["skill"].lower(), [])) for s in latest["skills"] if s["status"] != "met"]


@app.template_global()
def world_state(view, places=()):
    """What the 3D scene shows: the user's own bridge, or an example until they pick a job.

    `places` are the jobs in its city, on the page where you choose one.
    """
    latest = latest_analysis()
    if latest:
        role, score, skills = latest["role_name"], latest["score"], latest["skills"]
    else:
        role, score, skills = "", 0, gap({}, next(iter(role_skills().values()), {"": LEVELS[0]}))[1]
    learning = {}
    for course in my_courses("status = 'In progress'"):
        name = course["missing_skill"].lower()
        learning[name] = max(learning.get(name, 0), RANK[course["difficulty"]])
    return {"view": view, "places": places, "mine": bool(latest), "role": role, "score": score, "you": g.user["name"],
            "skills": [{"skill": s["skill"], "have": s["have"], "need": s["need"],
                        "lifting": learning.get(s["skill"].lower(), 0)} for s in skills]}


# --- Accounts ------------------------------------------------------------

def recent(action, detail=""):
    """How many times something was logged from this visitor's address in the last 15 minutes."""
    return row("SELECT COUNT(*) FROM activity_log WHERE action = ? AND detail = ? AND ip = ?"
               " AND created_at > datetime('now', 'localtime', '-15 minutes')", action, detail, request.remote_addr)[0]


def sign_in(user_id):
    session.clear()
    session["user_id"] = user_id


@app.route("/register", methods=["GET", "POST"])
def register():
    if not g.user["is_guest"]:
        return redirect(url_for("profile"))
    if request.method == "POST":
        try:
            name, email = field("name", "your name", 100), email_field()
            interest = field("career_interest", "your career interest", required=False)
            if len(request.form.get("password", "")) < 8:
                raise Invalid("Use a password of at least 8 characters.")
            with db():
                user_id = (g.user if g.user is not VISITOR else new_guest())["user_id"]
                db().execute(  # the guest's own row becomes the account, so nothing they did is lost
                    "UPDATE users SET name = ?, email = ?, password = ?, career_interest = ?, is_guest = 0,"
                    " registration_date = date('now', 'localtime') WHERE user_id = ?",
                    (name, email, generate_password_hash(request.form["password"]), interest, user_id))
                log("registered", email, user_id)
            sign_in(user_id)
            flash("Account created. Your progress is saved to it.")
            return redirect(url_for("analysis"))
        except sqlite3.IntegrityError:
            flash("That email address already has an account. Log in instead.", "error")
        except Invalid as error:
            flash(str(error), "error")
    return render_template("register.html", roles=job_roles())


@app.route("/login", methods=["GET", "POST"])
def login():
    if not g.user["is_guest"]:
        return redirect(url_for("analysis"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()[:100]
        user = row("SELECT * FROM users WHERE email = ?", email)
        # ponytail: limit is per email and address; add a per-email one if attacks come from many addresses
        if recent("login failed", email) >= 5:
            flash("Too many failed attempts. Wait 15 minutes, then try again.", "error")
        elif user and check_password_hash(user["password"], request.form.get("password", "")):
            sign_in(user["user_id"])
            with db():
                log("logged in", user_id=user["user_id"])
            return redirect(url_for("analysis"))
        else:
            with db():
                log("login failed", email)
            flash("That email and password don't match an account.", "error")
    return render_template("login.html")


@app.post("/logout")
def logout():
    """Log out, or for a guest, clear everything they added."""
    with db():
        if g.user["is_guest"]:
            db().execute("DELETE FROM users WHERE user_id = ?", (g.user["user_id"],))
        else:
            log("logged out")
    session.clear()
    flash("Everything you added is cleared." if g.user["is_guest"] else "You're logged out.")
    return redirect(url_for("home"))


@app.route("/profile", methods=["GET", "POST"])
def profile():
    if g.user["is_guest"]:
        return redirect(url_for("register"))
    if request.method == "POST":
        try:
            values = (field("name", "your name", 100), field("education", "your education", required=False),
                      field("career_interest", "your career interest", required=False))
            with db():
                db().execute("UPDATE users SET name = ?, education = ?, career_interest = ? WHERE user_id = ?",
                             (*values, g.user["user_id"]))
                log("updated profile")
            flash("Profile saved.")
            return redirect(url_for("profile"))
        except Invalid as error:
            flash(str(error), "error")
    return render_template("profile.html", roles=job_roles())


# --- Jobs, analysis and courses ------------------------------------------

@app.get("/")
def home():
    return render_template("home.html", courses=row("SELECT COUNT(*) FROM courses")[0])


@app.get("/jobs")
def jobs():
    query = " ".join(request.args.get("q", "").split())[:60]
    have, required = {s["skill_name"]: s["skill_level"] for s in user_skills()}, role_skills()
    every = {}
    for role in job_roles():
        score, skills = gap(have, required[role["role_id"]])
        every[role["role_name"]] = {**role, "score": score, "skills": skills}
    found, names = closest_jobs(query, [(name, job["description"], required[job["role_id"]])
                                        for name, job in every.items()])
    places = [{"name": name, "lit": 0 if name not in names else 1 if found else 1 - names.index(name) / 5}
              for name in every]  # the closer the job, the brighter its beam
    return render_template("jobs.html", jobs=[every[name] for name in names or every], places=places,
                           query=query, found=found, close=bool(names))


@app.route("/analysis", methods=["GET", "POST"])
def analysis():
    if request.method == "POST":
        role = row("SELECT * FROM job_roles WHERE role_id = ?", request.form.get("role_id")) or abort(404)
        with db():
            analyse(role["role_id"])
            log("analysed skills", role["role_name"])
        return redirect(url_for("analysis"))
    if not (latest := latest_analysis()):
        return redirect(url_for("jobs"))
    first = {skill["skill"]: courses[0] for skill, courses in course_plan(latest) if courses}  # a course for each gap
    return render_template("analysis.html", analysis=latest, first=first, gap=next(iter(first), ""))


@app.get("/courses")
def courses():
    if not (latest := latest_analysis()):
        return redirect(url_for("jobs"))
    return render_template("courses.html", analysis=latest, plan=course_plan(latest))


@app.route("/plan", methods=["GET", "POST"])
def plan():
    """What to study each week, and when the user's job is in reach. Worked out afresh from today each time."""
    if not (latest := latest_analysis()):
        return redirect(url_for("jobs"))
    if request.method == "POST":
        hours = request.form.get("hours", "")
        if hours.isdecimal() and len(hours) < 3 and 1 <= int(hours) <= 60:
            with db():
                db().execute("UPDATE users SET hours = ? WHERE user_id = ?", (int(hours), g.user["user_id"]))
                log("made study plan", latest["role_name"])
        else:
            flash("Enter a number of hours between 1 and 60.", "error")
        return redirect(url_for("plan"))
    steps = study.steps(latest["skills"], {s["skill_name"].casefold(): RANK[s["skill_level"]] for s in user_skills()})
    current = {(skill, LEVELS[rank - 1]) for skill, rank, _ in steps}
    ticked = [t for t in rows("SELECT * FROM ticks WHERE user_id = ? ORDER BY rowid", g.user["user_id"])
              if (t["skill_name"], t["level"]) in current]
    weeks = g.user["hours"] and study.weeks(steps, {(t["skill_name"], t["level"], t["topic"]) for t in ticked},
                                            g.user["hours"], date.today())
    return render_template("plan.html", analysis=latest, steps=steps, weeks=weeks, ticked=ticked,
                           topic_hours=study.TOPIC_HOURS,
                           finish=f"{weeks[-1]['end'].day} {weeks[-1]['end']:%B %Y}" if weeks else "")


@app.post("/plan/tick")
def tick():
    """Tick off a topic or project in the plan, or put it back."""
    skill, level, topic = (request.form.get(name, "") for name in ("skill", "level", "topic"))
    if skill not in GUIDE or level not in LEVELS or topic not in (*GUIDE[skill][level][0], GUIDE[skill][level][1]):
        abort(400)
    with db():
        db().execute("INSERT OR IGNORE INTO ticks VALUES (?, ?, ?, ?)" if request.form.get("done") else
                     "DELETE FROM ticks WHERE user_id = ? AND skill_name = ? AND level = ? AND topic = ?",
                     (g.user["user_id"], skill, level, topic))
        log("ticked off" if request.form.get("done") else "unticked", f"{skill}, {level}")
    return redirect(url_for("plan"))


@app.get("/learn/<path:name>")
def learn(name):
    """How to get from what the user knows of a skill to Advanced, one stage per level. The job may need less."""
    name = canonical(name)
    guide = GUIDE.get(name) or abort(404)
    have = {s["skill_name"].casefold(): RANK[s["skill_level"]] for s in user_skills()}
    latest = latest_analysis()
    need = next((s["need"] for s in latest["skills"] if s["skill"].casefold() == name.casefold()), 0) if latest else 0
    mine = {c["course_id"]: c for c in my_courses("missing_skill = ? COLLATE NOCASE", name)}
    courses = [mine.get(c["course_id"], c) for c in
               rows("SELECT *, NULL AS recommendation_id, '' AS status FROM courses WHERE skill_covered = ?", name)]
    stages = [(level, *guide[level], [c for c in courses if c["difficulty"] == level])
              for level in LEVELS if level in guide]
    return render_template("learn.html", name=name, have=have.get(name.casefold(), 0), need=need, stages=stages,
                           role=latest["role_name"] if need else "",
                           first=[(skill, level, have.get(skill.casefold(), 0) >= RANK[level])
                                  for skill, level in guide["first"].items()])


@app.route("/quiz/<path:name>", methods=["GET", "POST"])
def quiz(name):
    """Check a skill one level at a time, from Beginner. The result sets the user's level."""
    name = canonical(name)
    levels = QUIZ.get(name) or abort(404)
    saved = row("SELECT * FROM skills WHERE user_id = ? AND skill_name = ?", g.user["user_id"], name)
    have, passed = (RANK[saved["skill_level"]], saved["quizzed"]) if saved else (0, 0)
    if passed == len(LEVELS):
        return render_template("quiz.html", name=name, have=have, level=None)
    level, questions = LEVELS[passed], levels[passed]
    if request.method == "GET":
        return render_template("quiz.html", name=name, have=have, level=level, rank=passed + 1, need=PASS, questions=[
            (question, random.sample(options, len(options))) for question, *options in questions])
    if request.form.get("level") != level:  # sent from an old page
        return redirect(url_for("quiz", name=name))
    marked = [(question, right, request.form.get(f"q{number}", "")) for number, (question, right, *_) in enumerate(questions)]
    score = sum(answer == right for _, right, answer in marked)
    now = max(have, passed + 1) if score >= PASS else passed
    with db():
        if now:
            save_skills([(name, LEVELS[now - 1])], "Manual")
            db().execute("UPDATE skills SET quizzed = ? WHERE user_id = ? AND skill_name = ?",
                         (passed + (score >= PASS), g.user["user_id"], name))
        else:
            db().execute("DELETE FROM skills WHERE user_id = ? AND skill_name = ?", (g.user["user_id"], name))
        log("passed quiz" if score >= PASS else "failed quiz", f"{name}, {level}")
        refresh(milestone=now != have)
    return render_template("quiz.html", name=name, have=now, before=have, level=level, rank=passed + 1, need=PASS,
                           marked=marked, score=score)


@app.post("/courses/<int:course_id>/start")
def start_course(course_id):
    """Start any course, including one that the user's job doesn't call for."""
    course = row("SELECT * FROM courses WHERE course_id = ?", course_id) or abort(404)
    with db():
        db().execute("INSERT INTO recommendations (user_id, course_id, missing_skill, status, is_current)"
                     " VALUES (?, ?, ?, 'In progress', 0)"
                     " ON CONFLICT (user_id, course_id) DO UPDATE SET status = 'In progress'",
                     (g.user["user_id"], course_id, canonical(course["skill_covered"])))
        log("course in progress", course["course_name"])
    flash(f"{course['course_name']} is in progress.")
    return redirect(url_for("progress"))


@app.post("/courses/<int:recommendation_id>/status")
def course_status(recommendation_id):
    status, level = request.form.get("status"), request.form.get("level")
    if status not in STATUSES:
        abort(400)
    course = row("SELECT * FROM recommendations JOIN courses USING (course_id)"
                 " WHERE recommendation_id = ? AND user_id = ?", recommendation_id, g.user["user_id"]) or abort(404)
    skill = canonical(course["skill_covered"])
    current = row("SELECT skill_level FROM skills WHERE user_id = ? AND skill_name = ?", g.user["user_id"], skill)
    raised = (status == "Completed" and level in LEVELS
              and RANK[level] > (RANK[current["skill_level"]] if current else 0))
    with db():
        db().execute("UPDATE recommendations SET status = ? WHERE recommendation_id = ?", (status, recommendation_id))
        if raised:
            save_skills([(skill, level)], "Course")
        log(f"course {status.lower()}", course["course_name"])
        refresh(milestone=True)
    flash({"Recommended": f"Removed {course['course_name']} from your courses.",
           "In progress": f"{course['course_name']} is in progress.",
           "Completed": f"Completed {course['course_name']}."}[status]
          + (f" {skill} is now {level}." if raised else ""))
    return redirect(url_for("progress"))


@app.get("/progress")
def progress():
    if not (latest := latest_analysis()):
        return redirect(url_for("jobs"))
    history = []
    for entry in rows("SELECT * FROM analyses WHERE user_id = ? AND role_id = ? ORDER BY analysis_id",
                      g.user["user_id"], latest["role_id"]):
        if not history or history[-1]["score"] != entry["score"]:
            history.append(entry)
    return render_template("progress.html", analysis=latest, history=history[-12:],
                           active=my_courses("status = 'In progress'"), completed=my_courses("status = 'Completed'"))


# --- Skills and resume ---------------------------------------------------

@app.route("/skills", methods=["GET", "POST"])
def skills():
    """List skills, or save one. An empty level removes it."""
    if request.method == "POST":
        live = request.form.get("live")  # sent by the level buttons, which show the change themselves
        try:
            name, level = canonical(field("name", "a skill", 100)), request.form.get("level", "")
            pairs = skill_rows([name], [level]) if level else []
            with db():
                save_skills(pairs, "Manual")
                if not pairs:
                    db().execute("DELETE FROM skills WHERE user_id = ? AND skill_name = ?", (g.user["user_id"], name))
                log("saved skill" if pairs else "removed skill", name)
                refresh()
            if not live:
                flash(f"{name} saved as {level}." if pairs else f"{name} removed.")
        except Invalid as error:
            flash(str(error), "error")
        if request.form.get("then") == "path" and canonical(request.form.get("name", "")) in GUIDE:
            return redirect(url_for("learn", name=canonical(request.form["name"])))
        return redirect(url_for("analysis" if live == "analysis" else "skills"))
    return render_template("skills.html", skills=user_skills(), known=known_skills())


@app.post("/resume")
def resume():
    """Read the upload in memory and show what was found. Nothing is saved until the user confirms."""
    upload = request.files.get("resume")
    if not upload or not upload.filename:
        flash("Choose a PDF or DOCX file first.", "error")
        return redirect(url_for("skills"))
    if recent("resume not read") >= 10:  # each try can keep other visitors waiting
        flash("Too many files couldn't be read. Wait 15 minutes, or add your skills by hand.", "error")
        return redirect(url_for("skills"))
    try:
        found = extract_skills(resume_text(upload.stream, upload.filename), known_skills())
    except ValueError as error:
        with db():
            log("resume not read")
        flash(str(error), "error")
        return redirect(url_for("skills"))
    if not found:
        flash("No skills were recognised in that resume. Add them by hand instead.", "error")
        return redirect(url_for("skills"))
    saved = {s["skill_name"].casefold(): s["skill_level"] for s in user_skills()}
    for skill in found:
        skill["saved"] = saved.get(skill["name"].casefold())
        if skill["saved"]:  # never suggest lowering a level the user already set
            skill["level"] = max(skill["saved"], skill["level"], key=RANK.get)
    with db():
        log("uploaded resume", f"{len(found)} skills found")
    return render_template("resume.html", found=found)


@app.post("/resume/confirm")
def confirm_resume():
    keep = set(request.form.getlist("keep"))
    submitted = zip(request.form.getlist("name"), request.form.getlist("level"))
    kept = [pair for number, pair in enumerate(submitted) if str(number) in keep]
    try:
        pairs = skill_rows(*zip(*kept)) if kept else []
        if not pairs:
            raise Invalid("No skills were ticked, so nothing was saved.")
        with db():
            save_skills(pairs, "Resume")
            log("saved resume skills", f"{len(pairs)} skills")
            refresh()
        flash(f"Saved {len(pairs)} skill{'s' if len(pairs) != 1 else ''} from your resume.")
    except Invalid as error:
        flash(str(error), "error")
    return redirect(url_for("analysis" if latest_analysis() else "skills"))


# --- Commands ------------------------------------------------------------

@app.cli.command("make-admin")
@click.argument("email")
def make_admin(email):
    """Give a registered user admin access."""
    with db():
        changed = db().execute("UPDATE users SET is_admin = 1 WHERE email = ?", (email,)).rowcount
    if not changed:
        raise click.ClickException(f"No account uses {email}. Register it in the app first.")
    click.echo(f"{email} is now an admin.")


@app.cli.command("backup")
def backup():
    """Copy the database to instance/backups. Safe while the app is running."""
    folder = database.PATH.parent / "backups"
    folder.mkdir(exist_ok=True)
    target = folder / f"app-{datetime.now():%Y%m%d-%H%M%S}.db"
    copy = sqlite3.connect(target)
    db().backup(copy)
    copy.close()
    click.echo(f"Saved {target}")
