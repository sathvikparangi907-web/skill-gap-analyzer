"""Put the site online with PythonAnywhere, or update it there. Run with: python publish.py

Follows PythonAnywhere's own example, https://github.com/pythonanywhere/upload-website
"""
import getpass
import io
import json
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).parent
PYTHON = "3.13"  # the newest version PythonAnywhere offers
API = "https://{}.pythonanywhere.com/api/v0/user/{}/"
SITE = "https://{}/"
MARK = "# Written by publish.py"
# The file PythonAnywhere starts the site with.
START = MARK + """, which replaces it each time you publish.
import os
import shutil
import sys
import time
import zipfile

home = {home!r}
update = home + "/update.zip"
if os.path.exists(update):  # just published, so unpack it over the old version. instance/ is left alone.
    shutil.rmtree(home + "/packages", ignore_errors=True)
    with zipfile.ZipFile(update) as files:
        files.extractall(home)
    os.remove(update)
os.environ.update(HTTPS="1", NETWORK_DISK="1", TZ="Asia/Kolkata")  # so dates are in Indian time
time.tzset()
sys.path[:0] = [home, home + "/packages"]

from app import app as application  # noqa: E402, F401
"""


class Problem(Exception):
    """Something the person publishing has to know about."""


def call(method, url, token, data=None, file=None):
    """Ask PythonAnywhere for something and return its answer."""
    headers = {"Authorization": f"Token {token}", "User-Agent": "publish.py"}
    body = urllib.parse.urlencode(data).encode() if data else None
    if file is not None:
        edge = secrets.token_hex(16)
        headers["Content-Type"] = f"multipart/form-data; boundary={edge}"
        body = (f'--{edge}\r\nContent-Disposition: form-data; name="content"; filename="content"\r\n\r\n'.encode()
                + file + f"\r\n--{edge}--\r\n".encode())
    with urllib.request.urlopen(urllib.request.Request(url, body, headers, method=method), timeout=300) as answer:
        return answer.read()


def pack():
    """The site and the packages it needs, as a zip. Accounts, keys and backups (instance/) are never included."""
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--no-compile",
                        "--target", folder, "--platform", "manylinux2014_x86_64", "--python-version", PYTHON,
                        "--only-binary", ":all:", "--requirement", ROOT / "requirements.txt"], check=True)
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as files:
            for path in Path(folder).rglob("*"):
                files.write(path, "packages" / path.relative_to(folder))
            for path in [*ROOT.glob("*.py"), ROOT / "schema.sql", *ROOT.glob("templates/**/*"), *ROOT.glob("static/**/*")]:
                if path.name not in ("publish.py", "test_app.py"):
                    files.write(path, path.relative_to(ROOT))
        return packed.getvalue()


def find_account(username, token):
    """(API address, site name, sites there already). An account is on PythonAnywhere's main or European system."""
    for region, ending in (("www", "pythonanywhere.com"), ("eu", "eu.pythonanywhere.com")):
        api = API.format(region, urllib.parse.quote(username))
        try:
            return api, f"{username}.{ending}".lower(), json.loads(call("GET", api + "webapps/", token))
        except urllib.error.HTTPError as error:
            if error.code not in (401, 403, 404):
                raise
    raise Problem("PythonAnywhere didn't accept that username and token. Copy both again from its Account page.")


def publish(username, token):
    """Create or update the site and return its address."""
    api, domain, sites = find_account(username, token)
    home = f"/home/{username}/skill-gap-analyzer"
    start = api + f"files/path/var/www/{domain.replace('.', '_')}_wsgi.py"
    site = api + f"webapps/{domain}/"
    exists = any(s["domain_name"].lower() == domain for s in sites)
    if exists and MARK.encode() not in call("GET", start, token):
        if input(f"There is a different site at {domain}. Type yes to replace it: ").strip().lower() != "yes":
            raise Problem("Nothing was changed.")

    print("Collecting the site and the packages it needs...")
    packed = pack()
    version = {"python_version": "python" + PYTHON.replace(".", "")}
    if not exists:
        print(f"Creating {domain}...")
        answer = json.loads(call("POST", api + "webapps/", token, {"domain_name": domain, **version}))
        if isinstance(answer, dict) and answer.get("status") == "ERROR":
            raise Problem(f"PythonAnywhere couldn't create the site: {answer.get('error_message', answer)}")
    print(f"Uploading {len(packed) / 1e6:.1f} MB...")
    call("POST", api + f"files/path{home}/update.zip", token, file=packed)
    call("POST", start, token, file=START.format(home=home).encode())
    if "/static/" not in [route["url"] for route in json.loads(call("GET", site + "static_files/", token))]:
        call("POST", site + "static_files/", token, {"url": "/static/", "path": home + "/static"})
    call("PATCH", site, token, {**version, "source_directory": home, "force_https": "True"})
    print("Starting it...")
    try:
        call("POST", site + "reload/", token)
    except urllib.error.HTTPError as error:
        if error.code != 409:  # it is only slow to start, so wait for it below
            raise
    address = SITE.format(domain)
    if not answers(address):
        try:
            log = call("GET", api + f"files/path/var/log/{domain}.error.log", token).decode(errors="replace")
        except urllib.error.HTTPError:
            log = "(it has none)"
        raise Problem(f"Everything is uploaded, but {address} isn't working. Its error log ends with:\n\n{log[-1500:]}")
    return address


def answers(address):
    """Wait up to two minutes for the site to show its first page."""
    give_up = time.monotonic() + 120
    while time.monotonic() < give_up:
        try:
            with urllib.request.urlopen(address, timeout=30) as page:
                if b"Start now" in page.read():
                    return True
        except OSError:  # not up yet
            pass
        time.sleep(3)
    return False


if __name__ == "__main__":
    try:
        name = input("PythonAnywhere username: ").strip()
        secret = "".join(filter(str.isalnum, getpass.getpass("API token (right-click to paste it, nothing will show): ")))
        print("\nOnline:", publish(name, secret))
        print("Free sites switch off after a month. Before then, log in to PythonAnywhere and extend it on the Web page.")
    except Problem as problem:
        sys.exit(str(problem))
    except urllib.error.HTTPError as error:
        sys.exit(f"PythonAnywhere answered {error.code} for {error.url}: {error.read().decode(errors='replace')[:500]}")
    except subprocess.CalledProcessError:
        sys.exit("The packages couldn't be downloaded. Check your internet connection, then run this again.")
    except OSError as error:
        sys.exit(f"PythonAnywhere couldn't be reached. Check your internet connection, then run this again. ({error})")
