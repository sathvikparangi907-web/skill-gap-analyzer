# AI Powered Skill Gap Analyzer and Course Provider

A website that shows how far you are from the job you want, as a 3D suspension bridge. Each skill the job needs is a
stretch of road: levels you have are lifted into place, and the gaps are matched to courses that fill them. The sun rises
as the bridge fills. Built from the project's Software Requirements Specification (SRS).

Anyone can use it straight away: press **Start now**, then search for a job or pick one from the city, where every job is
a tower. An account and a resume are both optional.

## Run it

Needs Python 3 (tested on 3.13 and 3.14). In PowerShell, from this folder:

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m flask run
```

Open http://127.0.0.1:5000. The first run creates `instance/app.db` with 9 job roles and a starting course catalogue.

| Task | Command |
| --- | --- |
| Give a registered user admin access | `.venv\Scripts\python -m flask make-admin name@example.com` |
| Back up the database, even while running | `.venv\Scripts\python -m flask backup` |
| Run the tests | `.venv\Scripts\python -m unittest` |
| Put it online, or update it there | `.venv\Scripts\python publish.py` (see [Putting it online](#putting-it-online)) |

## How it is organised

| File | What it does | SRS |
| --- | --- | --- |
| `app.py` | Home, choosing a job, skills, resume upload, analysis, courses, progress, optional accounts | 4.1 to 4.8 |
| `admin.py` | Managing courses, job roles, users and the activity log | 4.9 |
| `analysis.py` | AI module: job search, resume text, skill extraction, gap score, recommendations | 4.5 to 4.7 |
| `forms.py` | Form checks shared by both | NFR-25 |
| `db.py`, `schema.sql` | Database connection and tables | 6 |
| `seed.py` | Starting job roles and courses | 6.3 |
| `publish.py` | Puts the site online over HTTPS | NFR-12 |
| `templates/`, `static/style.css` | Pages and styling | 3.1 |
| `static/js/app.js` | Moves between pages without reloading and saves levels as you tap | 3.1 |
| `static/js/world.js` | The bridge, the job towers, the camera, and tapping or dragging the scene | 3.1 |
| `static/js/scenery.js` | Sky, fog, city and hills | 3.1 |

## The 3D scene

- It is drawn with [three.js](https://threejs.org), stored in `static/js/vendor`, so the site works without internet.
- Pages are ordinary HTML. The scene only shows what the page's `state` data says, so all the rules stay in Python.
- It lowers its own quality on slow computers. Without 3D support or JavaScript, a flat bridge is shown instead, and
  everything still works. It holds still for people whose system asks for less motion.
- To update three.js, put these lines in `entry.js`, then run `npm install three` and
  `npx esbuild entry.js --bundle --minify --format=esm --legal-comments=eof --outfile=three.js`:

  ```js
  export * from 'three';
  export { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js';
  export { RenderPass } from 'three/addons/postprocessing/RenderPass.js';
  export { UnrealBloomPass } from 'three/addons/postprocessing/UnrealBloomPass.js';
  export { OutputPass } from 'three/addons/postprocessing/OutputPass.js';
  export { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';
  ```

three.js is under the MIT licence and the Barlow fonts are under the Open Font License. Both licences are next to the files.

## Using it without an account

The first time a visitor picks a job or adds a skill, they get a guest row in `users` and a cookie that lasts 30 days.
Looking around saves nothing. Creating an account turns the guest row into the account, so nothing is lost. Guests who
have been away for 30 days are deleted when the server starts.

## How the job search works

1. It looks for the words in the job names, allowing for typos, parts of words and short forms, so "fullstack",
   "ML engineer" and "data sceintist" all find their job.
2. If no job has that name, it says so and lists up to 4 jobs closest to it, best first. Closeness comes from the words
   and skills a job shares with the search. `NEARBY` in `analysis.py` links everyday words to skills, such as "cloud" to
   AWS, Docker and Linux. **When a search should have found something, add its word there.**
3. If nothing is close, as with "chef", it says that and shows every job.

Jobs that admins add can be searched for straight away.

## How the analysis works

1. **Extraction.** Resume text is matched against a list of skills and their other names, so "reactjs" counts as React.
   Words such as "excel" or "C" only count where they are used as a skill. A level is read from nearby words, as in
   "Python (Advanced)". The user checks every result before it is saved.
2. **Gap.** Beginner, Intermediate and Advanced count as 1, 2 and 3. The score is the levels held divided by the levels
   the role needs. Being ahead in one skill does not make up for another.
3. **Courses.** For each gap, it picks courses above the user's level and up to the level needed, easiest first.

This is rule-based, as SRS 2.1 describes (keyword matching, classification and recommendation logic). `analysis.py` has no
web or database code, so a trained model can replace `extract_skills` or `recommend` later.

## Where it differs from the SRS

- **No login needed.** NFR-8 asks for a login before use. Here everything except the admin pages is open to anyone, and an
  account only makes progress available on other devices.
- **Job search** is an addition. The SRS only asks for a job role to be selected (FR-34).
- **The bridge page is the dashboard** in 3.1: it has the job, skills, gap, score and next course on one page.
- **SQLite instead of MySQL.** It is relational and needs no server, and PythonAnywhere's free plan has no MySQL for new
  accounts. Moving to MySQL means changing `db.py`, `schema.sql`, the `?` placeholders and the SQLite-only date and upsert
  clauses in the queries.
- **Extra tables:** `job_roles`, `role_skills`, `analyses` and `activity_log`, which FR-34, FR-38 and NFR-15 need.
- **Extra columns:** `is_admin` and `is_guest` on users, `url` on courses, `is_current` on recommendations.
- **Extra values:** courses can be "In progress", and skills can come from a completed "Course".

## Putting it online

`publish.py` puts the site on [PythonAnywhere](https://www.pythonanywhere.com), so anyone can open it while your computer
is off. The free Beginner plan is enough and needs no card.

1. Create a Beginner account and confirm the email they send. The username becomes the address,
   `username.pythonanywhere.com`.
2. On the Account page, open the **API token** tab and create a token. It gives full access to that account, so keep it to
   yourself.
3. In this folder, run `.venv\Scripts\python publish.py`, then enter the username and paste the token.

It prints the link when the site is up. Run it again to publish changes: everything people saved on the site is kept.
Nothing in `instance/` is uploaded, so the accounts on this computer stay here and the site starts with its own.

**Once a month, log in to PythonAnywhere and extend the site on its Web page.** Free sites are switched off after a month
otherwise, but nothing is deleted.

To run the site as an admin, register on it, then open a Bash console on PythonAnywhere and run the first line. The second
one saves a backup in `instance/backups`, which you can download from the Files page.

```bash
cd ~/skill-gap-analyzer && PYTHONPATH=packages python3.13 -m flask make-admin name@example.com
cd ~/skill-gap-analyzer && PYTHONPATH=packages python3.13 -m flask backup
```

Because strangers can use it, a resume that takes more than 5 seconds to read or unpacks to something huge is refused, and
10 unreadable files in 15 minutes from one address stop further uploads for a while.

Another host works too if it runs Python and keeps files. Serve `app:app` with a WSGI server behind an HTTPS proxy, not
with `flask run`, and set the environment variable `HTTPS=1`. Then cookies are only sent over HTTPS (NFR-12) and visitors
are told apart by the `X-Forwarded-For` address the proxy adds. If its disk is a network one, set `NETWORK_DISK=1` before
the first start too, so SQLite saves in a way that is safe there.
