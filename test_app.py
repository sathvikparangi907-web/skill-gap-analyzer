"""Run with: python -m unittest"""
import html
import io
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
import zipfile
import zlib
from datetime import date
from pathlib import Path
from unittest import mock

from flask import Flask, request
from werkzeug.serving import make_server

folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ["DATABASE"] = str(Path(folder.name) / "test.db")

import db  # noqa: E402
import guide  # noqa: E402
import quiz  # noqa: E402
import seed  # noqa: E402
import study  # noqa: E402
import analysis  # noqa: E402
import publish  # noqa: E402
from analysis import RANK, extract_skills, gap, recommend, resume_text  # noqa: E402
from app import app  # noqa: E402


def docx(*paragraphs):
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w") as archive:
        archive.writestr("word/document.xml", f"<w:document {ns}><w:body>{body}</w:body></w:document>")
    file.seek(0)
    return file


def pdf(text):
    stream = zlib.compress(f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET".encode()).decode("latin-1")
    objects = ["<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
               "<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R"
               "/Resources<</Font<</F1<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>>>>>>>",
               f"<</Length {len(stream)}/Filter/FlateDecode>>stream\n{stream}\nendstream"]
    out, offsets = "%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj{body}endobj\n"
    table = "".join(f"{offset:010} 00000 n \n" for offset in offsets)
    out += f"xref\n0 5\n0000000000 65535 f \n{table}trailer<</Size 5/Root 1 0 R>>\nstartxref\n{len(out)}\n%%EOF"
    return io.BytesIO(out.encode("latin-1"))


class Analysis(unittest.TestCase):
    def found(self, text, **kwargs):
        return {s["name"]: s["level"] if s["stated"] else None for s in extract_skills(text, **kwargs)}

    def test_levels(self):
        self.assertEqual(self.found("Python (Advanced), Java - Beginner, SQL"),
                         {"Python": "Advanced", "Java": "Beginner", "SQL": None})
        self.assertEqual(self.found("Proficient in Python, reactjs; basic knowledge of Docker."),
                         {"Python": "Advanced", "React": "Advanced", "Docker": "Beginner"})

    def test_aliases_and_symbols(self):
        self.assertEqual(set(self.found("Published two apps with Jetpack Compose")), {"Android"})
        self.assertEqual(set(self.found("Wrote unit testing guides")), {"Software Testing"})
        self.assertEqual(set(self.found("Skills: UI/UX, Figma")), {"UX Design", "Figma"})
        self.assertEqual(set(self.found("Languages: C, C++, C#, R and Go\nHTML5/CSS3, Node.js, MySQL\nmachine\nlearning")),
                         {"C", "C++", "C#", "R", "Go", "HTML", "CSS", "Node.js", "SQL", "Machine Learning"})

    def test_ai_goes_by_many_names(self):
        for text in ("Built chatbots with LLMs", "Skills: LangChain, Git", "Prompt Engineering (Advanced)", "GenAI"):
            self.assertIn("Generative AI", self.found(text), text)

    def test_ordinary_words_are_not_skills(self):
        self.assertEqual(self.found("I excel at teams and react quickly to go further. Plan C. V. Raman. R&D. JavaScripted."), {})
        self.assertEqual(set(self.found("Built reports in Excel for JavaScript users")), {"Excel", "JavaScript"})
        self.assertEqual(self.found("My projects spark curiosity"), {})
        self.assertEqual(set(self.found("Moved the nightly jobs to Spark and Airflow")), {"Apache Spark", "Apache Airflow"})

    def test_admin_skills_are_recognised(self):
        self.assertEqual(set(self.found("Wrote GraphQL queries", extra=["GraphQL"])), {"GraphQL"})

    def test_files(self):
        self.assertIn("Python", self.found(resume_text(docx("Skills", "Python, SQL"), "cv.DOCX")))
        self.assertIn("Kubernetes", self.found(resume_text(pdf("Docker, Kubernetes"), "cv.pdf")))
        for file, name in [(io.BytesIO(b"junk"), "cv.pdf"), (io.BytesIO(b"junk"), "cv.docx"),
                           (docx(""), "cv.docx"), (io.BytesIO(b"Python"), "cv.txt")]:
            with self.assertRaises(ValueError):
                resume_text(file, name)

    def test_awkward_files_dont_hold_everyone_up(self):
        for text in ("\n" * 30_000, "C, " * 10_000, "Python, " * 4_000):
            start = time.perf_counter()
            extract_skills(text)
            self.assertLess(time.perf_counter() - start, 1, text[:8])

        # thousands of words drawn one by one, and small files that unpack to huge ones
        for file, name, allowed in [(pdf("Python) Tj (" * 100_000), "cv.pdf", .5), (pdf("a" * 20_000_000), "cv.pdf", 60),
                                    (docx(*["Python"] * 200_000), "cv.docx", 60)]:
            start = time.perf_counter()
            with mock.patch.object(analysis, "READING_SECONDS", allowed), \
                    self.assertRaisesRegex(ValueError, "too long to read"):
                resume_text(file, name)
            self.assertLess(time.perf_counter() - start, 4, name)

    def test_gap(self):
        score, result = gap({"python": "Advanced", "SQL": "Beginner"},
                            {"Python": "Intermediate", "SQL": "Advanced", "Git": "Beginner"})
        self.assertEqual(score, 50)  # 2 + 1 + 0 of 6: extra Python doesn't make up for missing SQL
        self.assertEqual([(r["skill"], r["status"]) for r in result],
                         [("Python", "met"), ("SQL", "weak"), ("Git", "missing")])  # the job's own order

    def test_recommend(self):
        _, result = gap({"SQL": "Beginner"}, {"SQL": "Intermediate"})
        courses = [{"course_id": i, "skill_covered": "sql", "difficulty": d}
                   for i, d in enumerate(["Advanced", "Intermediate", "Beginner"])]
        ids = lambda *args: [course["course_id"] for course, _ in recommend(result, *args)]
        self.assertEqual(ids(courses), [1])
        self.assertEqual(ids(courses, {1}), [0])  # nothing left in range, so the next level up

    def test_job_search_finds_jobs_in_the_list(self):
        for query, expected in {
            "Data Scientist": ["Data Scientist"],
            "data": ["Data Analyst", "Data Engineer", "Data Scientist"],
            "developer": ["Android Developer", "Backend Developer", "Frontend Developer", "Full Stack Developer",
                          "Java Developer"],
            "android developer": ["Android Developer"],
            "data sci": ["Data Scientist"],                 # still typing
            "front-end dev": ["Frontend Developer"],        # another way to write it
            "fullstack": ["Full Stack Developer"],
            "AI engineer": ["AI Engineer"],
            "cloud engineer": ["Cloud Engineer"],
            "cyber security": ["Cybersecurity Analyst"],
            "data analytics": ["Data Analyst"],             # the field instead of the person
            "data science": ["Data Scientist"],
            "data engineering": ["Data Engineer"],
            "QA": ["QA Engineer"],
            "UI designer": ["UI/UX Designer"],
            "UX": ["UI/UX Designer"],
            "ML engineer": ["Machine Learning Engineer"],   # an abbreviation
            "data sceintist": ["Data Scientist"],           # a typo
            "Senior Java Developer job": ["Java Developer"],
        }.items():
            self.assertEqual(analysis.closest_jobs(query, seed.ROLES), (True, expected), query)

    def test_job_search_suggests_the_closest_jobs(self):
        for query, best in {
            "web designer": "UI/UX Designer",
            "graphic designer": "UI/UX Designer",
            "wordpress developer": "Frontend Developer",
            "cloud architect": "Cloud Engineer",
            "site reliability engineer": "DevOps Engineer",
            "ethical hacker": "Cybersecurity Analyst",
            "network engineer": "Cloud Engineer",
            "prompt engineer": "AI Engineer",
            "chatbot developer": "AI Engineer",
            "LLM": "AI Engineer",
            "android app developer": "Android Developer",
            "mobile app developer": "Android Developer",
            "iOS developer": "Android Developer",
            "flutter": "Android Developer",
            "statistician": "Data Scientist",
            "business analyst": "Data Analyst",
            "accountant": "Data Analyst",
            "database administrator": "Data Engineer",
            "ETL developer": "Data Engineer",
            "hadoop": "Data Engineer",
            "react": "Frontend Developer",                  # a skill rather than a job
            "kubernetes": "DevOps Engineer",
            "angular developer": "Frontend Developer",      # a skill none of the jobs list
            "tableau": "Data Analyst",
            "azure": "Cloud Engineer",
            "C": "Backend Developer",
            "tensorflow": "Machine Learning Engineer",
            "SOC analyst": "Cybersecurity Analyst",
            "software tester": "QA Engineer",
            "automation testing": "QA Engineer",
            "quality assurance": "QA Engineer",
            "SDET": "QA Engineer",
            "penetration tester": "Cybersecurity Analyst",  # another kind of tester
        }.items():
            found, jobs = analysis.closest_jobs(query, seed.ROLES)
            self.assertEqual((found, jobs[:1]), (False, [best]), f"{query}: {jobs}")
            self.assertLessEqual(len(jobs), 4, query)
        # a word many jobs share says less than a skill they need
        self.assertEqual(set(analysis.closest_jobs("python developer", seed.ROLES)[1]),
                         {"AI Engineer", "Backend Developer", "Data Scientist", "Machine Learning Engineer"})
        self.assertEqual(set(analysis.closest_jobs("software engineer", seed.ROLES)[1]),
                         {"Android Developer", "Backend Developer", "Full Stack Developer", "Java Developer"})

    def test_job_search_says_when_nothing_is_close(self):
        for query in ("chef", "civil engineer", "pilot", "IAS officer", "zzzz", "???", "   "):
            self.assertEqual(analysis.closest_jobs(query, seed.ROLES), (False, []), query)
        self.assertEqual(analysis.closest_jobs("jobs", seed.ROLES), (True, sorted(name for name, *_ in seed.ROLES)))

    def test_job_search_covers_jobs_an_admin_adds(self):
        roles = [*seed.ROLES, ("Pharmacist", "Prepares medicines in a hospital.", {"Chemistry": "Advanced"})]
        self.assertEqual(analysis.closest_jobs("pharmacist", roles), (True, ["Pharmacist"]))
        self.assertEqual(analysis.closest_jobs("hospital", roles), (False, ["Pharmacist"]))
        self.assertEqual(analysis.closest_jobs("chemist", roles), (False, ["Pharmacist"]))
        # its name decides between jobs that need the same skills, even if it looks like a plural
        roles = [*seed.ROLES, ("Backup Engineer", "", {"AWS": "Intermediate", "Docker": "Intermediate", "Linux": "Intermediate"})]
        self.assertEqual(analysis.closest_jobs("SRE", roles)[1][:2], ["DevOps Engineer", "Backup Engineer"])

    def test_catalogue_can_close_every_gap(self):
        best = {}
        for skill, level, *_ in seed.COURSES:
            best[skill] = max(best.get(skill, 0), RANK[level])
        for role, _, required in seed.ROLES:
            for skill, level in required.items():
                self.assertGreaterEqual(best.get(skill, 0), RANK[level], f"{role}: {skill}")


    def test_study_order(self):
        for role, _, required in seed.ROLES:
            with self.subTest(role=role):
                steps = study.steps(gap({}, required)[1], {})
                places = {(skill, level): place for place, (skill, level, _) in enumerate(steps)}
                self.assertEqual(len(places), len(steps))  # nothing twice
                for skill, level in required.items():
                    self.assertIn((skill, RANK[level]), places)
                for (skill, level), place in places.items():
                    if level > 1:
                        self.assertLess(places[skill, level - 1], place)
                    else:
                        for other, needed in guide.GUIDE[skill]["first"].items():
                            self.assertLess(places[other, RANK[needed]], place, f"{other} before {skill}")
        steps = study.steps(gap({"Python": "Beginner"}, {"PyTorch": "Beginner"})[1], {"python": 1})
        self.assertIn(("Python", 2, "Deep Learning"), steps)
        self.assertEqual(steps[-1], ("PyTorch", 1, ""))  # what the job itself asks for needs no reason

    def test_study_weeks(self):
        steps, today = [("Git", 1, ""), ("Flying", 1, "")], date(2026, 12, 30)
        weeks = study.weeks(steps, set(), 10, today)
        self.assertEqual((weeks[0]["start"], weeks[0]["end"], weeks[1]["start"]),
                         (today, date(2027, 1, 5), date(2027, 1, 6)))
        texts = [item["text"] for week in weeks for part in week["parts"] for item in part["items"] if not item["again"]]
        learn, build, _ = guide.GUIDE["Git"]["Beginner"]
        self.assertEqual(texts[:len(learn) + 1], [*learn, build])  # each once, in order
        self.assertEqual(len(texts), len(set(texts)))
        total = sum(hours for step in steps for *_, hours in study.items(*step[:2], set()))
        self.assertEqual(len(weeks), -(-total // 10))
        self.assertEqual(len(study.weeks(steps, set(), 1, today)), total)  # an hour a week still gets there
        fewer = study.weeks(steps, {("Git", "Beginner", text) for text in learn}, 10, today)
        self.assertLess(len(fewer), len(weeks))
        self.assertEqual(study.weeks([], set(), 10, today), [])


class Site(unittest.TestCase):
    def client(self, email=None, admin=False):
        """A new visitor, or someone with an account if there's an email address."""
        client = app.test_client()
        if email:
            self.assertIn("Account created", self.post(client, "/register", name="Test User", email=email,
                                                       password="long enough"))
            if admin:
                self.sql("UPDATE users SET is_admin = 1 WHERE email = ?", email)
        return client

    def post(self, client, url, /, page="/jobs", **data):
        token = re.search(r'name="csrf" value="([^"]+)"', client.get(page).text)[1]
        self.last = client.post(url, data={"csrf": token, **data}, follow_redirects=True)
        return self.last.text

    def sql(self, query, *args):
        con = db.connect()
        with con:
            found = con.execute(query, args).fetchall()
        con.close()
        return found

    def users(self):
        return self.sql("SELECT COUNT(*) FROM users")[0][0]

    def scene(self, page):
        """What the 3D bridge on a page is told to show."""
        return json.loads(re.search(r'id="state"[^>]*>(.*?)</script>', page, re.S)[1])

    def test_looking_around_saves_nothing(self):
        client, before = self.client(), self.users()
        for page in ("/", "/jobs", "/jobs?q=chef", "/skills", "/login", "/register"):
            self.assertEqual(client.get(page).status_code, 200)
        for page in ("/analysis", "/courses", "/progress"):
            self.assertEqual(client.get(page).location, "/jobs")
        self.assertEqual(client.get("/admin/").location, "/login")
        self.assertIn("Page not found", client.get("/missing").text)
        self.assertEqual(self.users(), before)

    def listed(self, page):
        return re.findall(r'data-job="([^"]+)"', page)

    def test_start_now_opens_the_job_page(self):
        client = self.client()
        page = client.get("/").text
        self.assertRegex(page, r'<a class="button[^"]*" href="/jobs">Start now</a>')
        self.assertEqual(self.listed(page), [])  # choosing happens on its own page
        page = client.get("/jobs").text
        self.assertEqual(self.listed(page), sorted(name for name, *_ in seed.ROLES))
        self.assertRegex(page, r'<input type="search" name="q"')

    def test_searching_on_the_job_page(self):
        client = self.client()
        page = client.get("/jobs?q=data+scientist").text
        self.assertEqual(self.listed(page), ["Data Scientist"])

        page = client.get("/jobs?q=web+designer").text
        self.assertIn("web designer\u201d isn't in our list yet", html.unescape(page))
        self.assertEqual(self.listed(page)[:2], ["UI/UX Designer", "Frontend Developer"])
        self.assertNotIn("Data Analyst", self.listed(page))
        self.assertIn("JavaScript, HTML, CSS, React, TypeScript, Git, REST APIs", page)  # to compare them by

        page = client.get("/jobs?q=chef").text
        self.assertIn("nothing here is close to it", page)
        self.assertEqual(len(self.listed(page)), len(seed.ROLES))  # so there is always something to pick

        page = client.get("/jobs?q=%3Cscript%3Ealert(1)%3C/script%3E").text
        self.assertNotIn("<script>alert(1)", page)

    def test_job_page_without_any_jobs(self):
        client = self.client()
        with unittest.mock.patch("app.job_roles", return_value=[]):
            for page in ("/jobs", "/jobs?q=data"):
                self.assertIn("No jobs have been added yet", client.get(page).text)

    def test_the_city_lights_up_what_was_found(self):
        places = self.scene(self.client().get("/jobs?q=web+designer").text)["places"]
        self.assertEqual(sorted(p["name"] for p in places), sorted(name for name, *_ in seed.ROLES))
        lit = {p["name"]: p["lit"] for p in places}
        self.assertEqual(lit["UI/UX Designer"], 1)
        self.assertGreater(lit["Frontend Developer"], 0)
        self.assertEqual(lit["Data Analyst"], 0)
        for quiet in ("/jobs", "/jobs?q=chef"):  # nothing found, so nothing stands out
            self.assertEqual({p["lit"] for p in self.scene(self.client().get(quiet).text)["places"]}, {0}, quiet)

    def test_pages_ask_for_the_3d_files_together(self):
        page = self.client().get("/").text  # found one by one, each would add a trip to a faraway server
        for file in ("world.js", "scenery.js", "vendor/three.js"):
            self.assertIn(f'<link rel="modulepreload" href="/static/js/{file}">', page)

    def test_whole_journey_without_an_account(self):
        client = self.client()
        page = self.post(client, "/analysis", role_id=1)
        self.assertIn("Data Analyst", page)
        self.assertIn("<strong>0%</strong> built", page)
        self.assertEqual(self.scene(page)["skills"][0], {"skill": "SQL", "have": 0, "need": 3, "lifting": 0})

        # Tapping levels saves them and moves the score, without filling the history.
        self.post(client, "/skills", name="Python", level="Advanced", live="analysis")
        page = self.post(client, "/skills", name="Excel", level="Intermediate", live="analysis")
        self.assertIn("<strong>26%</strong> built", page)  # Python 2 + Excel 2 of 15
        self.assertNotIn("class=\"flash", page)
        self.assertEqual(client.get("/progress").text.count("<meter"), 1)

        page = client.get("/courses").text
        self.assertIn("Intro to SQL", page)
        self.assertNotIn("Python for Everybody", page)
        course = re.search(r'/courses/(\d+)/status">(?:(?!</form>).)*Start course: Intro to SQL"', page, re.S)[1]
        page = self.post(client, f"/courses/{course}/status", status="In progress")
        self.assertIn("is in progress", page)
        self.assertEqual(self.scene(page)["skills"][0]["lifting"], 1)
        page = self.post(client, f"/courses/{course}/status", status="Completed", level="Beginner")
        self.assertIn("SQL is now Beginner", page)
        self.assertIn("1 of 1 course finished", page)
        self.assertIn("33%", page)
        self.assertNotIn("Intro to SQL", client.get("/courses").text)

        # Someone else can't touch it.
        self.post(self.client(), f"/courses/{course}/status", status="Recommended")
        self.assertEqual(self.last.status_code, 404)

        # Making an account keeps everything, and logging in brings it back.
        before = self.users()
        self.assertIn("<strong>33%</strong> built", self.post(
            client, "/register", name="Asha", email="asha@example.com", password="long enough"))
        self.assertEqual(self.users(), before)
        self.assertIn("logged out", self.post(client, "/logout"))
        self.assertNotIn("33%", client.get("/").text)
        self.assertIn("<strong>33%</strong> built", self.post(
            client, "/login", email="ASHA@example.com", password="long enough"))

    def test_each_action_saves_once(self):
        """A host's disk is slow and everyone waits for it. It also means an action is saved whole or not at all."""
        client, plain, seen = self.client(), db.connect, []

        def traced():
            con = plain()
            con.set_trace_callback(seen.append)
            return con

        self.post(client, "/skills", name="Excel", level="Beginner")  # so the visitor has their row
        with mock.patch("db.connect", traced):
            for url, data in [("/analysis", dict(role_id=1)), ("/skills", dict(name="SQL", level="Beginner")),
                              ("/resume/confirm", dict(keep="0", name="Python", level="Beginner")),
                              (None, dict(status="In progress"))]:
                url = url or re.search(r'"(/courses/\d+/status)"', client.get("/courses").text)[1]
                seen.clear()
                self.post(client, url, **data)
                self.assertEqual((self.last.status_code, seen.count("COMMIT")), (200, 1), url)

    def test_every_skill_has_a_way_to_the_level_each_job_needs(self):
        for role, _, required in seed.ROLES:
            for skill, level in required.items():
                with self.subTest(role=role, skill=skill):
                    for step in analysis.LEVELS[:RANK[level]]:
                        learn, build, ready = guide.GUIDE[skill][step]
                        self.assertGreaterEqual(len(learn), 3)
                        self.assertTrue(build and ready)

        def before(skill, seen=()):
            self.assertNotIn(skill, seen, "each of these skills needs the other first")
            for other, level in guide.GUIDE[skill]["first"].items():
                self.assertIn(level, guide.GUIDE[other])
                before(other, (*seen, skill))
        for skill in guide.GUIDE:
            before(skill)

    def test_every_skill_goes_up_to_advanced(self):
        courses = {(skill, level) for skill, level, *_ in seed.COURSES}
        for skill, steps in guide.GUIDE.items():
            for level in analysis.LEVELS:
                with self.subTest(skill=skill, level=level):
                    self.assertGreaterEqual(len(steps[level][0]), 3)
                    self.assertIn((skill, level), courses)

    def test_going_beyond_the_job(self):
        client = self.client()
        role = self.sql("SELECT role_id FROM job_roles WHERE role_name = 'AI Engineer'")[0][0]
        self.post(client, "/analysis", role_id=role)
        score = self.scene(self.post(client, "/skills", name="Docker", level="Intermediate", live="analysis"))["score"]
        page = client.get("/learn/Docker").text
        self.assertIn("AI Engineer doesn't ask for this level", page)
        self.assertIn("I've reached Advanced", page)
        course = re.findall(r'action="(/courses/\d+/start)"', page)[-1]
        self.assertIn("Docker Engine security is in progress", self.post(client, course))
        self.assertIn("In progress</a>", client.get("/learn/Docker").text)
        page = self.post(client, "/skills", name="Docker", level="Advanced", then="path")
        self.assertIn("You're at Advanced, the highest level", page)
        self.assertEqual(self.scene(page)["score"], score)  # more than the job needs doesn't count twice
        self.assertEqual(self.post(client, "/courses/99999/start"), self.last.text)
        self.assertEqual(self.last.status_code, 404)

    def test_learning_path(self):
        client = self.client()
        self.assertEqual(client.get("/learn/Juggling").status_code, 404)
        self.assertIn("Reach Intermediate", client.get("/learn/CI/CD").text)  # without a job, and a slash in the name
        role = self.sql("SELECT role_id FROM job_roles WHERE role_name = 'Machine Learning Engineer'")[0][0]
        self.post(client, "/analysis", role_id=role)
        for page in ("/analysis", "/courses"):
            self.assertIn('href="/learn/PyTorch"', client.get(page).text)
        page = client.get("/learn/pytorch").text
        for text in ("Machine Learning Engineer needs Intermediate", "Know these first", 'href="/learn/Deep%20Learning"',
                     "Reach Beginner", "Reach Intermediate", "Learn the Basics", "Start course", "Tensors"):
            self.assertIn(text, page)
        self.assertIn("Reach Advanced", page)

        page = self.post(client, "/skills", name="PyTorch", level="Beginner", then="path")
        self.assertIn("PyTorch saved as Beginner", page)
        self.assertIn("<h1>Learn PyTorch</h1>", page)  # back on the same page
        self.assertEqual(page.count("I've reached"), 1)
        page = self.post(client, "/skills", name="PyTorch", level="Intermediate", then="path")
        self.assertIn("You've reached the level this job needs", page)
        self.assertIn("I've reached Advanced", page)

    def test_quiz_questions(self):
        self.assertEqual(set(quiz.QUIZ), set(guide.GUIDE))
        everything = []
        for skill, levels in quiz.QUIZ.items():
            self.assertEqual([len(questions) for questions in levels], [5, 5, 5], skill)
            for questions in levels:  # choosing the longest answer each time mustn't be a way to pass
                seen = [[len(text.replace("`", "")) for text in question[1:]] for question in questions]
                self.assertLess(sum(right > max(wrong) for right, *wrong in seen), quiz.PASS, skill)
            for question, right, *wrong in sum(levels, []):
                with self.subTest(skill=skill, question=question):
                    self.assertEqual(len({right, *wrong}), 3)
                    self.assertTrue(all(text == text.strip() != "" for text in (question, right, *wrong)))
                    everything.append((skill, question))
        self.assertEqual(len(everything), len(set(everything)))

    def test_code_is_set_as_code(self):
        self.assertEqual(app.jinja_env.filters["code"]("Use `<a>` & b"), "Use <code>&lt;a&gt;</code> &amp; b")
        self.assertEqual(app.jinja_env.filters["code"]('"<b>"'), '<span class="hang">"</span>&lt;b&gt;&#34;')
        for skill, levels in quiz.QUIZ.items():
            for text in sum(sum(levels, []), ()):
                self.assertEqual(text.count("`") % 2, 0, text)

    def take(self, client, skill, level, right=5):
        """Answer the quiz for a level, with this many right."""
        answers = {f"q{number}": question[1 if number < right else 2]
                   for number, question in enumerate(quiz.QUIZ[skill][RANK[level] - 1])}
        return html.unescape(self.post(client, f"/quiz/{skill}", level=level, **answers))

    def level(self, client, skill):
        with client.session_transaction() as session:
            found = self.sql("SELECT skill_level, quizzed FROM skills WHERE user_id = ? AND skill_name = ?",
                             session["user_id"], skill)
        return tuple(found[0]) if found else None

    def test_quiz_goes_up_a_level_at_a_time(self):
        client, users = self.client(), self.users()
        self.assertEqual(client.get("/quiz/Juggling").status_code, 404)
        page = client.get("/quiz/ci/cd").text
        self.assertIn("CI/CD: Beginner quiz", page)
        self.assertEqual(page.count('type="radio"'), 15)
        self.assertEqual(self.users(), users)  # looking saves nothing
        role = self.sql("SELECT role_id FROM job_roles WHERE role_name = 'Machine Learning Engineer'")[0][0]
        self.post(client, "/analysis", role_id=role)
        self.assertIn('href="/quiz/PyTorch"', client.get("/analysis").text)
        self.assertIn('href="/quiz/PyTorch"', client.get("/learn/PyTorch").text)

        page = self.take(client, "PyTorch", "Beginner", right=4)
        self.assertIn("You passed the Beginner quiz", page)
        self.assertIn("4 of 5", page)
        self.assertEqual(self.level(client, "PyTorch"), ("Beginner", 1))
        self.assertEqual(next(s["have"] for s in self.scene(page)["skills"] if s["skill"] == "PyTorch"), 1)
        self.assertIn("PyTorch: Intermediate quiz", client.get("/quiz/PyTorch").text)
        self.take(client, "PyTorch", "Beginner", right=0)  # an old page: this level is already passed
        self.assertEqual(self.level(client, "PyTorch"), ("Beginner", 1))
        self.take(client, "PyTorch", "Advanced")  # nor can a level be skipped
        self.assertEqual(self.level(client, "PyTorch"), ("Beginner", 1))
        for level in ("Intermediate", "Advanced"):
            page = self.take(client, "PyTorch", level)
        self.assertEqual(self.level(client, "PyTorch"), ("Advanced", 3))
        self.assertIn("You've passed every PyTorch quiz", html.unescape(client.get("/quiz/PyTorch").text))

    def test_quiz_corrects_a_level_that_was_too_high(self):
        client = self.client()
        self.post(client, "/skills", name="SQL", level="Advanced")
        self.assertIn("your level will change from Advanced", client.get("/quiz/SQL").text)
        self.assertIn("Your SQL level stays at Advanced", self.take(client, "SQL", "Beginner"))
        self.assertEqual(self.level(client, "SQL"), ("Advanced", 1))  # not shown to be wrong yet
        page = self.take(client, "SQL", "Intermediate", right=3)
        self.assertIn("3 of 5", page)
        self.assertIn("Your SQL level is now Beginner", page)
        self.assertNotIn("Right answer:", page)  # or trying again would prove nothing
        self.assertEqual(self.level(client, "SQL"), ("Beginner", 1))
        self.post(client, "/skills", name="SQL", level="Intermediate")  # set by hand, so the quiz still stands at 1
        self.assertEqual(self.level(client, "SQL"), ("Intermediate", 1))

        self.post(client, "/skills", name="Git", level="Beginner")
        self.assertIn("You don't have a Git level now", self.take(client, "Git", "Beginner", right=0))
        self.assertIsNone(self.level(client, "Git"))
        self.post(client, "/quiz/Git", level="Beginner")  # nothing answered
        self.assertEqual(self.last.status_code, 200)

    def test_study_plan(self):
        client = self.client()
        self.assertEqual(client.get("/plan").location, "/jobs")
        role = self.sql("SELECT role_id FROM job_roles WHERE role_name = 'Machine Learning Engineer'")[0][0]
        self.post(client, "/analysis", role_id=role)
        page = client.get("/plan").text
        self.assertIn("Make my plan", page)
        self.assertNotIn("Next 7 days", page)
        for wrong in ("0", "61", "00101", "ten", "", "\u00b2"):
            self.assertIn("between 1 and 60", self.post(client, "/plan", hours=wrong), wrong)
        slow = html.unescape(self.post(client, "/plan", hours="5"))
        finish = r"Finish by (\d+ \w+ \d{4})"
        page = html.unescape(self.post(client, "/plan", hours="20"))
        self.assertNotEqual(re.search(finish, slow)[1], re.search(finish, page)[1])
        for text in ("Next 7 days", "estimate", "Needed for Machine Learning", 'href="/quiz/Python"', 'href="/plan"'):
            self.assertIn(text, page)
        self.assertIn(f"{date.today().day} {date.today():%b} to", page)

        topic = guide.GUIDE["Python"]["Beginner"][0][0]
        tick = {"skill": "Python", "level": "Beginner", "topic": topic}
        self.assertNotIn("Ticked off", page)
        for _ in range(2):  # twice is the same as once
            page = html.unescape(self.post(client, "/plan/tick", done="1", **tick))
        self.assertIn("Ticked off (1)", page)
        self.assertNotIn("Ticked off", self.post(client, "/plan/tick", done="", **tick))
        self.post(client, "/plan/tick", done="1", **{**tick, "topic": "Nonsense"})
        self.assertEqual(self.last.status_code, 400)

        self.post(client, "/skills", name="Python", level="Advanced")
        self.assertNotIn('data-skill="Python"', client.get("/plan").text)
        for skill, level in next(needs for name, _, needs in seed.ROLES if name == "Machine Learning Engineer").items():
            self.post(client, "/skills", name=skill, level=level)
        self.assertIn("You made it across", client.get("/plan").text)

    def test_each_skill_has_its_own_card(self):
        client = self.client()
        role = self.sql("SELECT role_id FROM job_roles WHERE role_name = 'AI Engineer'")[0][0]
        self.post(client, "/analysis", role_id=role)
        self.post(client, "/skills", name="Python", level="Advanced", live="analysis")
        page = html.unescape(self.post(client, "/skills", name="Machine Learning", level="Beginner", live="analysis"))
        cards = {name: (hidden, text) for name, hidden, text in
                 re.findall(r'<section class="panel next"[^>]*data-for="([^"]*)"( hidden)?>(.*?)</section>', page, re.S)}
        self.assertEqual(set(cards), set(next(needs for name, _, needs in seed.ROLES if name == "AI Engineer")))
        self.assertEqual([name for name, (hidden, _) in cards.items() if not hidden], ["Generative AI"])
        for text in ("You're at Beginner. This job needs Intermediate.", "How to learn Machine Learning",
                     "Intermediate Machine Learning", "Start course", "Back to my next gap"):
            self.assertIn(text, cards["Machine Learning"][1])
        self.assertIn("You have the level this job needs.", cards["Python"][1])
        self.assertIn(">Go back</a>", client.get("/learn/Docker").text)

    def test_changing_skills(self):
        client = self.client()
        self.assertIn("SQL saved as Beginner", self.post(client, "/skills", name="mysql", level="Beginner"))
        self.assertIn("Choose a level", self.post(client, "/skills", name="SQL", level="Wizard", live="skills"))
        self.assertIn("Enter a skill", self.post(client, "/skills", name=" ", level="Beginner"))
        self.assertIn('data-level="1"', client.get("/skills").text)
        self.assertIn("SQL removed", self.post(client, "/skills", name="SQL", level=""))
        self.assertNotIn("data-level", client.get("/skills").text)

    def test_resume_is_optional(self):
        client = self.client()
        page = self.post(client, "/resume", resume=(docx("Python (Advanced), Excel, Tableau"), "cv.docx"))
        self.assertIn("We found 3 skills", page)
        self.assertNotIn("Tableau", client.get("/skills").text.split("</datalist>")[1])  # not saved until confirmed
        page = self.post(client, "/resume/confirm", keep=["0", "1"], name=["Python", "Excel", "Tableau"],
                         level=["Advanced", "Intermediate", "Beginner"])
        self.assertIn("Saved 2 skills", page)
        page = self.post(client, "/resume", resume=(io.BytesIO(b"x" * 6_000_000), "cv.pdf"))
        self.assertEqual(self.last.status_code, 413)
        self.assertIn("over 5 MB", page)

    def test_starting_over(self):
        client, before = self.client(), self.users()
        self.post(client, "/skills", name="SQL", level="Beginner")
        self.assertEqual(self.users(), before + 1)
        self.assertIn("is cleared", self.post(client, "/logout"))
        self.assertEqual(self.users(), before)
        self.assertNotIn("data-level", client.get("/skills").text)

    def test_accounts(self):
        self.client("taken@example.com")
        client = self.client()
        self.post(client, "/skills", name="SQL", level="Beginner")
        for expected, email, password in [("already has an account", "TAKEN@example.com", "long enough"),
                                          ("full email address", "nope", "long enough"),
                                          ("at least 8", "a@b.co", "short")]:
            self.assertIn(expected, self.post(client, "/register", name="A", email=email, password=password))
        self.assertIn('data-level="1"', client.get("/skills").text)  # a failed try loses nothing
        stored = self.sql("SELECT password FROM users WHERE email = 'taken@example.com'")[0][0]
        self.assertTrue(stored.startswith("scrypt:"))
        guest = self.sql("SELECT email FROM users WHERE is_guest = 1")[0][0]
        self.assertIn("match an account", self.post(client, "/login", email=guest, password=""))  # guests can't be logged into

    def test_login_limit(self):
        self.client("limit@example.com")
        client = self.client()
        for _ in range(5):
            self.assertIn("match an account", self.post(client, "/login", email="limit@example.com", password="wrong"))
        self.assertIn("Too many failed attempts", self.post(
            client, "/login", email="limit@example.com", password="long enough"))

    def test_unreadable_resume_limit(self):
        client = self.client()
        client.environ_base["REMOTE_ADDR"] = "203.0.113.9"
        for _ in range(10):
            self.assertIn("be read", self.post(client, "/resume", resume=(io.BytesIO(b"junk"), "cv.pdf")))
        self.assertIn("Too many files", self.post(client, "/resume", resume=(docx("Python"), "cv.docx")))
        self.assertIn("We found 1 skill", self.post(self.client(), "/resume", resume=(docx("Python"), "cv.docx")))

    def test_posts_need_a_token(self):
        self.assertEqual(self.client().post("/skills", data={"csrf": ""}).status_code, 400)
        self.assertEqual(self.client("token@example.com").post("/logout").status_code, 400)

    def test_admin(self):
        user = self.client("plain@example.com")
        for page in ("courses", "courses/new", "roles", "roles/1", "users", "users/1", "activity"):
            self.assertEqual(user.get(f"/admin/{page}").status_code, 403)
        self.post(user, "/admin/courses/1/delete")
        self.assertEqual(self.last.status_code, 403)

        client = self.client("admin@example.com", admin=True)
        for page in ("courses", "courses/1", "roles", "roles/1", "users", "users/1", "activity"):
            self.assertEqual(client.get(f"/admin/{page}").status_code, 200)
        course = dict(course_name="Rust <b>Book</b>", provider="P", skill_covered="Rust", difficulty="Beginner",
                      description="D")
        self.assertIn("Start the link with", self.post(client, "/admin/courses/new", **course, url="javascript:alert(1)"))
        self.assertIn("Rust &lt;b&gt;Book", self.post(client, "/admin/courses/new", **course))
        self.assertIn("Systems Engineer saved", self.post(
            client, "/admin/roles/new", role_name="Systems Engineer",
            name=["Rust", "reactjs", "C", ""], level=["Advanced", "Beginner", "Beginner", "Beginner"]))
        self.assertIn("already has that name", self.post(
            client, "/admin/roles/new", role_name="systems engineer", name="Rust", level="Beginner"))
        role_id = self.sql("SELECT role_id FROM job_roles WHERE role_name = 'Systems Engineer'")[0][0]
        order = re.findall(r'name="name" value="([^"]+)"', client.get(f"/admin/roles/{role_id}").text)
        self.assertEqual(order, ["Rust", "React", "C"])  # so saving the form doesn't reshuffle the bridge
        me, them = (self.sql("SELECT user_id FROM users WHERE email = ?", email)[0][0]
                    for email in ("admin@example.com", "plain@example.com"))
        self.assertIn("Rust &lt;b&gt;Book", self.post(client, "/analysis", role_id=role_id))
        self.assertIn("deleted", self.post(client, f"/admin/roles/{role_id}/delete"))
        self.assertEqual(client.get("/").status_code, 200)
        self.post(client, f"/admin/users/{me}/delete")
        self.assertEqual(self.last.status_code, 400)
        self.post(client, f"/admin/users/{me}", name="Admin", email="admin@example.com")
        self.assertEqual(client.get("/admin/users").status_code, 200)  # still an admin
        self.post(client, f"/admin/users/{them}/delete")
        self.assertEqual(user.get("/admin/users").location, "/login")  # signed out along with the account


class Online(unittest.TestCase):
    def test_visitors_are_told_apart_behind_a_host(self):
        """A host passes every visitor on from its own address, and says who it was in a header."""
        ask = '''if True:
            import re, app, db
            client = app.app.test_client()
            page = client.get("/login")
            token = re.search('name="csrf" value="([^"]+)"', page.text)[1]
            client.post("/login", data={"csrf": token, "email": "x", "password": "x"}, base_url="https://localhost",
                        headers={"X-Forwarded-For": "198.51.100.1, 203.0.113.7", "Cookie": page.headers["Set-Cookie"]})
            print(db.connect().execute("SELECT ip FROM activity_log").fetchone()[0], "Secure" in page.headers["Set-Cookie"])
        '''
        for https, expected in {"1": "203.0.113.7 True", "": "127.0.0.1 False"}.items():  # else anyone could fake it
            environment = {**os.environ, "HTTPS": https, "DATABASE": str(Path(folder.name) / f"online{https}.db")}
            done = subprocess.run([sys.executable, "-c", ask], env=environment, capture_output=True, text=True)
            self.assertEqual(done.stdout.strip(), expected, done.stderr)


class Publishing(unittest.TestCase):
    """publish.py, with a stand-in for PythonAnywhere that keeps what it is sent."""

    def setUp(self):
        self.files, self.sites, self.routes, self.calls = {}, [], [], []
        host = Flask("host")

        @host.route("/<region>/<user>/<path:path>", methods=["GET", "POST", "PATCH"])
        def api(region, user, path):
            if (region, user, request.headers.get("Authorization")) != ("eu", "asha", "Token secret"):
                return "", 401
            if request.method != "GET":
                self.calls.append((request.method, path, request.form.to_dict()))
            if path.startswith("files/path/"):
                name = path.removeprefix("files/path")
                if request.method == "GET":
                    return self.files.get(name) or ("", 404)
                self.files[name] = request.files["content"].read()
            elif path == "webapps/" and request.method == "POST":
                self.sites.append({"domain_name": request.form["domain_name"]})
            elif path.endswith("/static_files/") and request.method == "POST":
                self.routes.append(request.form.to_dict())
            return self.routes if path.endswith("/static_files/") else self.sites

        @host.get("/site/<domain>")
        def site(domain):
            return "Start now"

        logging.getLogger("werkzeug").setLevel(logging.ERROR)
        server = make_server("127.0.0.1", 0, host)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        for name, value in {"API": f"http://127.0.0.1:{server.port}/{{}}/{{}}/",
                            "SITE": f"http://127.0.0.1:{server.port}/site/{{}}",
                            "subprocess.run": mock.DEFAULT, "print": mock.DEFAULT}.items():
            patch = mock.patch(f"publish.{name}", value, create=name == "print")
            patch.start()
            self.addCleanup(patch.stop)

    def test_publishing_and_updating(self):
        publish.publish("asha", "secret")
        self.assertEqual(self.sites, [{"domain_name": "asha.eu.pythonanywhere.com"}])
        self.assertEqual(self.routes, [{"url": "/static/", "path": "/home/asha/skill-gap-analyzer/static"}])
        start = self.files["/var/www/asha_eu_pythonanywhere_com_wsgi.py"].decode()
        compile(start, "wsgi.py", "exec")
        for setting in ("'/home/asha/skill-gap-analyzer'", 'HTTPS="1"', 'NETWORK_DISK="1"'):
            self.assertIn(setting, start)
        method, path, settings = self.calls[-2]
        self.assertEqual((method, path, settings["force_https"]), ("PATCH", "webapps/asha.eu.pythonanywhere.com/", "True"))
        self.assertEqual(self.calls[-1][1], "webapps/asha.eu.pythonanywhere.com/reload/")

        sent = zipfile.ZipFile(io.BytesIO(self.files["/home/asha/skill-gap-analyzer/update.zip"])).namelist()
        for needed in ("app.py", "schema.sql", "templates/admin/users.html", "static/js/vendor/three.js"):
            self.assertIn(needed, sent)
        # the accounts and secret key on this computer stay on it
        self.assertEqual([name for name in sent if re.match(r"instance|\.|test_|publish|.*\.db", name)], [])

        publish.publish("asha", "secret")
        self.assertEqual((len(self.sites), len(self.routes)), (1, 1))

    def test_another_site_is_not_replaced_without_asking(self):
        self.sites.append({"domain_name": "asha.eu.pythonanywhere.com"})
        self.files["/var/www/asha_eu_pythonanywhere_com_wsgi.py"] = b"# a different project"
        with mock.patch("builtins.input", return_value="no"), self.assertRaisesRegex(publish.Problem, "Nothing was changed"):
            publish.publish("asha", "secret")
        self.assertEqual(self.calls, [])
        with mock.patch("builtins.input", return_value="yes"):
            publish.publish("asha", "secret")
        self.assertIn(b"skill-gap-analyzer", self.files["/var/www/asha_eu_pythonanywhere_com_wsgi.py"])

    def test_a_site_that_does_not_start(self):
        with mock.patch("publish.answers", return_value=False):
            with self.assertRaisesRegex(publish.Problem, "isn't working"):
                publish.publish("asha", "secret")
            self.files["/var/log/asha.eu.pythonanywhere.com.error.log"] = b"ImportError: no such thing"
            with self.assertRaisesRegex(publish.Problem, "isn't working(.|\n)*ImportError: no such thing"):
                publish.publish("asha", "secret")

    def test_wrong_username_or_token(self):
        for username, token in [("asha", "wrong"), ("asha k", "secret"), ("asha@example.com", "secret"), ("", "")]:
            with self.assertRaisesRegex(publish.Problem, "username and token"):
                publish.publish(username, token)


class Upgrade(unittest.TestCase):
    def run_sql(self, *statements):
        con = db.connect()
        with con:
            for statement in statements:
                found = con.execute(statement).fetchall()
        con.close()
        return [tuple(row) for row in found]

    def test_new_jobs_reach_an_older_database(self):
        pilot = ("Pilot", "Flies planes.", {"Flying": "Beginner"})
        lesson = ("Flying", "Beginner", "First flight", "Flight school", "1 hour", "https://example.com/", "Taking off.")
        find = "SELECT role_name, skill_name FROM job_roles JOIN role_skills USING (role_id) WHERE role_name = "
        with (mock.patch.object(db, "PATH", Path(folder.name) / "few-jobs.db"),
              mock.patch.object(seed, "ROLES", seed.ROLES[:9])):
            db.init()
            self.run_sql("PRAGMA user_version = 0",  # as made by the first version
                         "DELETE FROM job_roles WHERE role_name = 'Java Developer'")
            with (mock.patch.object(seed, "ROLES", [*seed.ROLES, pilot]),
                  mock.patch.object(seed, "COURSES", [*seed.COURSES, lesson])):
                db.init()
                self.assertEqual(self.run_sql(find + "'Pilot'"), [("Pilot", "Flying")])
                self.assertEqual(self.run_sql("SELECT COUNT(*) FROM courses"), [(len(seed.COURSES),)])
                self.assertEqual(self.run_sql(find + "'Java Developer'"), [])  # an admin deleted it
                self.run_sql("DELETE FROM job_roles WHERE role_name = 'Pilot'")
                db.init()
                self.assertEqual(self.run_sql(find + "'Pilot'"), [])

    def test_new_courses_reach_an_older_database(self):
        courses = seed.COURSES
        with (mock.patch.object(db, "PATH", Path(folder.name) / "few-courses.db"),
              mock.patch.object(seed, "COURSES", seed.COURSES[:87])):
            db.init()
            self.run_sql("PRAGMA application_id = 0", "DELETE FROM courses WHERE course_id = 1")  # an admin deleted it
            with mock.patch.object(seed, "COURSES", courses):
                for _ in range(2):  # and only once
                    db.init()
                    self.assertEqual(self.run_sql("SELECT COUNT(*) FROM courses"), [(len(courses) - 1,)])

    def test_older_database_and_idle_guests(self):
        def names():
            return dict(self.run_sql("SELECT name, is_guest FROM users"))

        run = self.run_sql
        add = "INSERT INTO users (user_id, name, email, password, registration_date, is_guest) VALUES "
        with mock.patch.object(db, "PATH", Path(folder.name) / "old.db"):
            db.init()
            run("INSERT INTO users (name, email, password, registration_date) VALUES ('Old', 'o@x.co', 'x', '2020-01-01')",
                "ALTER TABLE users DROP COLUMN is_guest", "ALTER TABLE skills DROP COLUMN quizzed",
                "ALTER TABLE users DROP COLUMN hours", "DROP TABLE ticks")  # as made by the first version
            db.init()
            self.assertEqual(names(), {"Old": 0})
            self.assertEqual(run("SELECT quizzed FROM skills"), [])
            self.assertEqual(run("SELECT hours FROM users"), [(0,)])
            self.assertEqual(run("SELECT * FROM ticks"), [])
            run(add + "(7, 'Idle', 'g7', '', '2020-01-01', 1), (8, 'Back', 'g8', '', '2020-01-01', 1),"
                      " (9, 'New', 'g9', '', date('now', 'localtime'), 1)",
                "INSERT INTO activity_log (user_id, action, detail, ip) VALUES (8, 'saved skill', '', '')")
            db.init()
            self.assertEqual(names(), {"Old": 0, "Back": 1, "New": 1})

    def test_storage_suits_the_disk(self):
        """WAL copes best with many people saving at once, but can't work on the network disks that hosts use."""
        def mode(name, network):
            with mock.patch.multiple(db, create=True, PATH=Path(folder.name) / name, NETWORK_DISK=network):
                db.init()
                con = db.connect()
                found = con.execute("PRAGMA journal_mode").fetchone()[0]
                con.close()
                return found

        self.assertEqual(mode("local-disk.db", False), "wal")
        self.assertEqual(mode("network-disk.db", True), "delete")
        self.assertEqual(mode("network-disk.db", False), "delete")  # commands in the host's console aren't told, so must not switch


if __name__ == "__main__":
    unittest.main()
