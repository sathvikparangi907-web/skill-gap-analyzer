"""Admin pages. app.guard() checks that the user is an admin before any of these run."""
import sqlite3

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from analysis import canonical
from db import db, log, row, rows
from forms import Invalid, email_field, field, skill_rows

admin = Blueprint("admin", __name__, url_prefix="/admin")


@admin.get("/")
def home():
    return redirect(url_for("admin.courses"))


@admin.get("/courses")
def courses():
    return render_template("admin/courses.html", courses=rows(
        "SELECT c.*, COUNT(r.recommendation_id) AS learners FROM courses c LEFT JOIN recommendations r"
        " ON r.course_id = c.course_id AND r.status != 'Recommended'"
        " GROUP BY c.course_id ORDER BY skill_covered, course_name"))


@admin.route("/courses/new", methods=["GET", "POST"])
@admin.route("/courses/<int:course_id>", methods=["GET", "POST"])
def course(course_id=None):
    current = (row("SELECT * FROM courses WHERE course_id = ?", course_id) or abort(404)) if course_id else None
    if request.method == "POST":
        try:
            values = {
                "course_name": field("course_name", "a course name"),
                "provider": field("provider", "a provider", 100),
                "duration": field("duration", "the duration", 50, required=False),
                "url": field("url", "the link", 300, required=False),
                "description": field("description", "a description", 2000),
                "course_id": course_id,
            }
            values["skill_covered"], values["difficulty"] = (
                skill_rows([field("skill_covered", "the skill it covers", 100)], [request.form.get("difficulty")])[0])
            if values["url"] and not values["url"].startswith(("https://", "http://")):
                raise Invalid("Start the link with https://.")
            with db():
                db().execute(
                    "UPDATE courses SET course_name = :course_name, provider = :provider, duration = :duration,"
                    " url = :url, description = :description, skill_covered = :skill_covered, difficulty = :difficulty"
                    " WHERE course_id = :course_id" if course_id else
                    "INSERT INTO courses (course_name, provider, duration, url, description, skill_covered, difficulty)"
                    " VALUES (:course_name, :provider, :duration, :url, :description, :skill_covered, :difficulty)",
                    values)
                log("admin saved course", values["course_name"])
            flash(f"{values['course_name']} saved.")
            return redirect(url_for("admin.courses"))
        except Invalid as error:
            flash(str(error), "error")
    skills = rows("SELECT DISTINCT skill_name FROM role_skills ORDER BY skill_name")
    return render_template("admin/course.html", current=current, skills=skills)


@admin.get("/roles")
def roles():
    return render_template("admin/roles.html", roles=rows(
        "SELECT r.*, COUNT(s.skill_name) AS skills FROM job_roles r LEFT JOIN role_skills s USING (role_id)"
        " GROUP BY r.role_id ORDER BY role_name"))


@admin.route("/roles/new", methods=["GET", "POST"])
@admin.route("/roles/<int:role_id>", methods=["GET", "POST"])
def role(role_id=None):
    current = (row("SELECT * FROM job_roles WHERE role_id = ?", role_id) or abort(404)) if role_id else None
    required = [tuple(r) for r in
                rows("SELECT skill_name, required_level FROM role_skills WHERE role_id = ? ORDER BY rowid", role_id)]
    if request.method == "POST":
        names, levels = request.form.getlist("name"), request.form.getlist("level")
        required = [pair for pair in zip(names, levels) if pair[0].strip()]
        try:
            name = field("role_name", "a role name", 100)
            description = field("description", "the description", 500, required=False)
            pairs = skill_rows(names, levels)
            if not pairs:
                raise Invalid("Add at least one required skill.")
            with db():
                if role_id:
                    db().execute("UPDATE job_roles SET role_name = ?, description = ? WHERE role_id = ?",
                                 (name, description, role_id))
                    db().execute("DELETE FROM role_skills WHERE role_id = ?", (role_id,))
                else:
                    role_id = db().execute("INSERT INTO job_roles (role_name, description) VALUES (?, ?)",
                                           (name, description)).lastrowid
                db().executemany("INSERT INTO role_skills VALUES (?, ?, ?)", [(role_id, *pair) for pair in pairs])
                log("admin saved role", name)
            flash(f"{name} saved.")
            return redirect(url_for("admin.roles"))
        except sqlite3.IntegrityError:
            flash("Another role already has that name.", "error")
        except Invalid as error:
            flash(str(error), "error")
    skills = {canonical(r[0]) for r in rows("SELECT skill_covered FROM courses UNION SELECT skill_name FROM role_skills")}
    return render_template("admin/role.html", current=current, required=required, skills=sorted(skills, key=str.casefold))


@admin.get("/users")
def users():
    return render_template("admin/users.html", users=rows("SELECT * FROM users WHERE is_guest = 0 ORDER BY name"),
                           guests=row("SELECT COUNT(*) FROM users WHERE is_guest = 1")[0])


@admin.route("/users/<int:user_id>", methods=["GET", "POST"])
def user(user_id):
    current = row("SELECT * FROM users WHERE user_id = ?", user_id) or abort(404)
    if request.method == "POST":
        try:
            values = (field("name", "a name", 100), email_field(), field("education", "the education", required=False),
                      field("career_interest", "the career interest", required=False))
            # Admins can't demote themselves, so there is always at least one left.
            is_admin = user_id == g.user["user_id"] or "is_admin" in request.form
            with db():
                db().execute("UPDATE users SET name = ?, email = ?, education = ?, career_interest = ?, is_admin = ?"
                             " WHERE user_id = ?", (*values, is_admin, user_id))
                log("admin saved user", values[1])
            flash(f"{values[0]} saved.")
            return redirect(url_for("admin.users"))
        except sqlite3.IntegrityError:
            flash("Another account already uses that email address.", "error")
        except Invalid as error:
            flash(str(error), "error")
    return render_template("admin/user.html", current=current)


@admin.post("/<any(courses, roles, users):kind>/<int:item_id>/delete")
def delete(kind, item_id):
    if kind == "users" and item_id == g.user["user_id"]:
        abort(400, "You can't delete your own account while you're logged in with it.")
    table, key, label = {"courses": ("courses", "course_id", "course_name"),
                         "roles": ("job_roles", "role_id", "role_name"),
                         "users": ("users", "user_id", "email")}[kind]
    with db():
        found = db().execute(f"SELECT {label} FROM {table} WHERE {key} = ?", (item_id,)).fetchone() or abort(404)
        db().execute(f"DELETE FROM {table} WHERE {key} = ?", (item_id,))
        log(f"admin deleted {kind[:-1]}", found[0])
    flash(f"{found[0]} deleted.")
    return redirect(url_for(f"admin.{kind}"))


@admin.get("/activity")
def activity():
    return render_template("admin/activity.html", entries=rows(
        "SELECT l.*, u.email, u.is_guest FROM activity_log l LEFT JOIN users u USING (user_id) ORDER BY log_id DESC LIMIT 200"))
