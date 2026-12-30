# AI Powered Skill Gap Analyzer and Course Provider

A website that shows how far you are from the job you want, as a 3D suspension bridge. Each skill the job needs is a
stretch of road: the levels you have are lifted into place, and the gaps are matched to courses that fill them.

Anyone can use it: press **Start now**, then search for a job or pick one from the city. An account and a resume are both
optional.

![The home page: a 3D bridge leading to the job you want](docs/home.jpg)

## How it works

1. **Your skills.** Set your level for each skill, take a short quiz to check it, or upload a resume.
2. **The gap.** The score is the levels you have divided by the levels the job needs.
3. **Courses.** For each gap, it suggests courses that take you up to the level the job needs, easiest first.
4. **The plan.** Say how many hours a week you have, and it sets out what to learn each week and a finish date.

If the job you search for isn't there, it shows the closest ones.

## Run it

Needs Python 3.13 or newer. In PowerShell, from this folder:

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m flask run
```

Then open http://127.0.0.1:5000.

| Task | Command |
| --- | --- |
| Make a registered user an admin | `.venv\Scripts\python -m flask make-admin name@example.com` |
| Back up the database | `.venv\Scripts\python -m flask backup` |
| Run the tests | `.venv\Scripts\python -m unittest` |

## Put it online

`publish.py` puts the site on [PythonAnywhere](https://www.pythonanywhere.com), where the free Beginner plan is enough.

1. Create a Beginner account. The site's address will be `username.pythonanywhere.com`.
2. On the Account page, open the **API token** tab and create a token. Keep it to yourself.
3. Run `.venv\Scripts\python publish.py`, then enter the username and token. Run it again to publish changes.

Once a month, log in there and extend the site on the **Web** page, or it switches off.

To be an admin on the online site, register on it, then run this in a Bash console on PythonAnywhere:

```bash
cd ~/skill-gap-analyzer && PYTHONPATH=packages python3.13 -m flask make-admin name@example.com
```
