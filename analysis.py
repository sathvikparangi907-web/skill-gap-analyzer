"""AI module: finds jobs, reads skills out of a resume, measures the gap to a role, picks courses.

Rule-based text analysis with no database or web code, so any function here can be
replaced by a trained model later (NFR-32) without touching the rest of the app.
"""
import re
import time
import zipfile
from dataclasses import fields
from difflib import SequenceMatcher
from os.path import commonprefix
from xml.etree import ElementTree

from pypdf import Configuration, PdfReader, apply_configuration
from pypdf.errors import LimitReachedError

# Other visitors may have to wait while a resume is read, so give up on one that takes long or unpacks to
# something huge. No real resume comes near these limits.
READING_SECONDS = 5
PDF_LIMITS = {"stream_parsing_work_maximum_count": 1_000_000,
              **{f.name: 10_000_000 for f in fields(Configuration) if f.name.endswith("maximum_output_length")}}
LEVELS = ("Beginner", "Intermediate", "Advanced")
RANK = {level: number for number, level in enumerate(LEVELS, 1)}

# Skill -> other ways people write it.
SKILLS = {
    "Python": (), "Java": (), "C": (), "C++": ("cpp",), "C#": ("c sharp",), "Go": ("golang",), "R": (),
    "PHP": (), "Kotlin": (), "Swift": (), "MATLAB": (),
    "Android": ("android studio", "android sdk", "jetpack compose"),
    "JavaScript": ("js", "es6", "ecmascript"), "TypeScript": ("ts",), "HTML": ("html5",), "CSS": ("css3",),
    "React": ("react.js", "reactjs", "react js"), "Angular": ("angularjs",), "Vue.js": ("vue", "vuejs"),
    "Node.js": ("nodejs", "node js", "express.js", "expressjs"), "REST APIs": ("rest api", "restful", "restful apis"),
    "Django": (), "Flask": (), "Spring Boot": ("springboot", "spring framework"),
    "SQL": ("mysql", "postgresql", "postgres", "sqlite", "pl/sql", "sql server"), "MongoDB": ("mongo",),
    "Excel": ("ms excel", "microsoft excel"), "Power BI": ("powerbi",), "Tableau": (),
    "Pandas": (), "NumPy": (), "Statistics": ("statistical analysis",),
    "Data Visualization": ("data visualisation", "matplotlib", "seaborn"),
    "Machine Learning": ("ml", "scikit-learn", "sklearn"), "Deep Learning": ("neural networks",),
    "PyTorch": (), "TensorFlow": ("keras",), "NLP": ("natural language processing",),
    "Generative AI": ("gen ai", "genai", "llm", "llms", "large language models", "prompt engineering", "langchain"),
    "Git": ("github", "gitlab"), "Linux": ("ubuntu", "unix", "shell scripting", "bash"),
    "Apache Spark": ("spark", "pyspark"), "Apache Airflow": ("airflow",),
    "Docker": (), "Kubernetes": ("k8s",), "AWS": ("amazon web services",), "Azure": (),
    "Google Cloud": ("gcp", "google cloud platform"), "Terraform": (),
    "CI/CD": ("ci cd", "github actions", "jenkins", "continuous integration"),
    "Data Structures and Algorithms": ("data structures", "data structures & algorithms", "dsa"),
    "Networking": ("computer networks", "computer networking", "tcp/ip"),
    "Cybersecurity": ("cyber security", "information security", "network security"),
    "Software Testing": ("manual testing", "automation testing", "test automation", "unit testing"),
    "Selenium": ("selenium webdriver",), "Agile": ("scrum",),
    "UX Design": ("ux", "ui/ux", "ui design", "user experience", "wireframing"), "Figma": (),
    "Accessibility": ("a11y", "wcag"),
}
CANONICAL = {word.casefold(): name for name, aliases in SKILLS.items() for word in (name, *aliases)}

# Also ordinary English words, so they only count in a list or with a capital letter.
AMBIGUOUS = {"excel", "react", "networking", "swift", "flask", "agile", "angular", "unix", "spark"}

LEVEL_WORDS = {"beginner": 1, "basic": 1, "basics": 1, "novice": 1, "familiar": 1, "intermediate": 2,
               "advanced": 3, "expert": 3, "proficient": 3, "proficiency": 3}
LEVEL = rf"\b({'|'.join(LEVEL_WORDS)})\b"
LEVEL_AFTER = re.compile(rf"\s*[(\[:–-]\s*{LEVEL}", re.I)       # "Python (Advanced)"
LEVEL_BEFORE = re.compile(rf"{LEVEL}(?!\s*[,;|)\]])", re.I)     # "Proficient in Python, Java"


def canonical(name):
    """'  reactjs ' -> 'React'. Unknown skills keep the user's wording."""
    name = " ".join(name.split())
    return CANONICAL.get(name.casefold(), name)


def _patterns(term):
    word = r"\s+".join(re.escape(part) for part in term.split())
    after = r"(?!\w|[+#]|\.\w)"
    if len(term) > 2 and term.casefold() not in AMBIGUOUS:
        return [re.compile(rf"(?<![\w+#])(?P<word>{word}){after}", re.I)]
    joiner = r"\s(?:and|&)\s"
    patterns = [re.compile(rf"(?:^|[,;|/•●▪·*(\[:]|[–-]\s|{joiner})\s*(?P<word>{word})"
                           rf"(?=\s*(?:$|[,;|/•●▪·*()\[\]:]|[–-]\s|\.(?:\s|$)|{joiner}))", re.I | re.M)]
    if len(term) > 2:
        patterns.append(re.compile(rf"(?<![\w+#])(?P<word>{term.capitalize()}|{term.upper()}){after}"))
    return patterns


def _stated_level(text, match):
    """Level the resume gives for this mention: 1 to 3, or 0 if it doesn't say."""
    if after := LEVEL_AFTER.match(text, match.end("word")):
        return LEVEL_WORDS[after[1].lower()]
    start = match.start("word")
    clause = re.split(r"\.\s|[;|\n]", text[max(0, start - 300):start])[-1]
    before = LEVEL_BEFORE.findall(clause)
    return LEVEL_WORDS[before[-1].lower()] if before else 0


def extract_skills(text, extra=()):
    """Find skills in resume text. `extra` adds skill names an admin has created."""
    text = re.sub(r"\n+", "\n", "\n".join(" ".join(line.split()) for line in text[:100_000].splitlines()))
    terms = {name: (name, *aliases) for name, aliases in SKILLS.items()}
    for name in extra:
        terms.setdefault(canonical(name), (name,))
    found = []
    for name, words in terms.items():
        levels = [_stated_level(text, match)
                  for word in words for pattern in _patterns(word) for match in pattern.finditer(text)]
        if levels:
            best = max(levels)
            found.append({"name": name, "level": LEVELS[(best or 2) - 1], "stated": best > 0})
    return found


def resume_text(file, filename):
    """Text of an uploaded PDF or DOCX. Raises ValueError with a message for the user."""
    extension = filename.rpartition(".")[2].lower()
    if extension not in ("pdf", "docx"):
        raise ValueError("Upload your resume as a PDF or DOCX file.")
    try:
        text = _pdf_text(file) if extension == "pdf" else _docx_text(file)
    except (TimeoutError, LimitReachedError) as error:
        raise ValueError("That file takes too long to read. Save it as a simpler PDF or DOCX, or add your skills by hand."
                         ) from error
    except Exception as error:  # a damaged or hostile file can fail anywhere inside the parsers
        raise ValueError("That file couldn't be read. Check that it opens and has no password.") from error
    if not text.strip():
        raise ValueError("That file has no readable text. If it is a scan, export the original as a PDF.")
    return text


def _pdf_text(file):
    give_up = time.monotonic() + READING_SECONDS

    def check(*_):
        if time.monotonic() > give_up:
            raise TimeoutError

    with apply_configuration(**PDF_LIMITS):
        return "\n".join(page.extract_text(visitor_operand_before=check) for page in PdfReader(file).pages[:20])


def _docx_text(file):
    # A .docx is a zip. Walking the XML also reaches tables and text boxes, where resumes often keep skills.
    with zipfile.ZipFile(file) as archive:
        if archive.getinfo("word/document.xml").file_size > 5_000_000:
            raise TimeoutError
        root = ElementTree.fromstring(archive.read("word/document.xml"))
    out = []
    for node in root.iter():
        tag = node.tag.rpartition("}")[2]
        if tag == "t":
            out.append(node.text or "")
        elif tag in ("p", "br", "tab"):
            out.append("\n")
    return "".join(out)


# --- Job search ----------------------------------------------------------------

# Skills and job words -> what people search for that is close to them. When a search should have
# found something, add its word here.
NEARBY = {
    ("HTML", "CSS", "JavaScript", "frontend"): "web website wordpress angular vue",
    ("UX Design", "Figma", "designer"): "design designer graphic",
    ("REST APIs", "SQL", "Git", "developer"): "software programmer programming coder coding php net ruby c c++ c# go",
    ("Kotlin", "Android", "REST APIs", "developer"): "mobile phone app application ios swift flutter",
    ("Java",): "game enterprise",
    ("AWS", "Docker", "Linux", "cloud"): "cloud azure google",
    ("AWS", "Docker", "Linux", "devops"): "infrastructure platform server system sysadmin reliability sre operations"
                                          " release",
    ("SQL", "Linux"): "database",
    ("SQL", "Apache Spark", "Apache Airflow"): "big etl warehouse pipeline hadoop kafka snowflake databricks",
    ("SQL", "REST APIs"): "mongodb django flask",
    ("Cybersecurity", "Networking", "Linux"): "security hacker hacking ethical penetration pentester forensics soc",
    ("Networking", "Linux"): "network it hardware telecom support helpdesk embedded iot firmware",
    ("Generative AI", "Machine Learning", "Deep Learning"): "ai artificial chatbot prompt gpt nlp",
    ("Machine Learning", "Deep Learning", "PyTorch"): "robotics robot vision tensorflow",
    ("Statistics", "Data Visualization"): "maths mathematician actuary research researcher numpy r matlab",
    ("Excel", "Power BI"): "analyst business finance financial accountant accounting marketing sales banking"
                           " consultant product project tableau",
    ("Software Testing", "Selenium"): "tester testing test automation quality assurance sdet bug",
}
SHORT = {"dev": "developer", "sde": "software developer", "swe": "software engineer", "dba": "database"}
FILLER = set("a an and at for in of the job role career work senior junior lead head intern internship fresher"
             " trainee remote".split())
COMMON = {"analyst", "engineer", "manager", "scientist"}  # sharing only one of these doesn't make two jobs alike


def _words(text):
    """'Front-end Devs, ML' -> ['front', 'end', 'developer', 'machine', 'learning']"""
    words = []
    for word in re.findall(r"[\w+#.]+", text.casefold()):
        word = CANONICAL.get(word.strip("."), word.strip(".")).casefold()
        for part in SHORT.get(re.sub("s$", "", word), word).split():
            words.append(re.sub(r"(?<=\w{3})(?<!s)s$", "", part))  # plurals
    return [word for word in words if word]


NEAR = {word: terms for terms, searches in NEARBY.items() for word in _words(searches)}


def closest_jobs(query, roles):
    """Search [(name, description, {skill: level needed})] for a job.

    Returns (True, the jobs it names), or (False, up to 4 jobs closest to it, best first).
    ponytail: compares words and related fields; use text embeddings if the list grows to hundreds of jobs.
    """
    query = re.sub(r"\b(entry[ -]level|(full|part)[ -]time)\b", " ", query, flags=re.I)
    if not (words := _words(query)):
        return False, []
    typed = [word for word in words if word not in FILLER]  # none left after "jobs", which matches them all
    names = {name: _words(name) for name, *_ in roles}
    in_names = {word for words in names.values() for word in words}
    known = in_names | {word for *_, skills in roles for skill in skills for word in _words(skill)}
    shared_by = {word: sum(word in words for words in names.values()) for word in in_names}

    def alike(word, others):
        """The word itself, or else one that it starts, is another form of or misspells."""
        if word in others:
            return word
        return word not in known and next((other for other in others if (
            len(word) > 2 and other.startswith(word) or len(commonprefix([word, other])) > 4
            or len(word) > 3 and SequenceMatcher(None, word, other).ratio() > .85)), None)

    whole = "".join(typed)
    found = [name for name, words in names.items() if all(alike(word, words) for word in typed)
             or len(whole) > 2 and any("".join(words[start:]).startswith(whole) for start in range(len(words)))]  # "fullstack"
    if found:
        return True, sorted(found)

    fields = [term for word in typed for term in NEAR.get(alike(word, NEAR), ())]
    scores = {}
    for name, description, skills in roles:
        score = sum(RANK[skills[term]] if term in skills else 3 * (set(_words(term)) <= set(names[name]))
                    for term in fields)
        about = _words(description)
        for word in typed:
            if word not in COMMON:
                match = alike(word, names[name])
                score += 4 / shared_by[match] ** .5 if match else word in about  # many jobs share "developer"
            score += max((RANK[level] for skill, level in skills.items()
                          if alike(word, [part for part in _words(skill) if part not in in_names])), default=0)
        if score:
            scores[name] = score + sum(word in COMMON and word in names[name] for word in typed)
    best = sorted(scores, key=lambda name: (-scores[name], name))
    return False, [name for name in best if scores[name] >= scores[best[0]] / 4][:4]


# --- Skill gap and courses -------------------------------------------------------

def gap(have, required):
    """Compare {skill: level} dicts. Returns (percent ready, one row per required skill)."""
    ranks = {skill.casefold(): RANK[level] for skill, level in have.items()}
    result = []
    for skill, level in required.items():
        need, got = RANK[level], ranks.get(skill.casefold(), 0)
        status = "met" if got >= need else "weak" if got else "missing"
        result.append({"skill": skill, "have": got, "need": need, "status": status})
    covered = sum(min(r["have"], r["need"]) for r in result)
    return 100 * covered // sum(r["need"] for r in result), result


def recommend(result, courses, completed=()):
    """Courses that close each gap, easiest first: [(course, skill)].

    ponytail: suggests every course in range; rank and cap them once a skill has dozens.
    """
    picks = []
    for r in result:
        if r["status"] == "met":
            continue
        useful = sorted((c for c in courses if c["skill_covered"].casefold() == r["skill"].casefold()
                         and RANK[c["difficulty"]] > r["have"] and c["course_id"] not in completed),
                        key=lambda c: RANK[c["difficulty"]])
        in_range = [c for c in useful if RANK[c["difficulty"]] <= r["need"]]
        picks += [(c, r["skill"]) for c in in_range or useful[:1]]
    return picks
