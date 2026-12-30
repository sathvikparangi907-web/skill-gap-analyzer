-- SRS section 6 tables, plus job roles, saved analyses and the activity log
-- that FR-34, FR-38 and NFR-15 need. AUTOINCREMENT stops a deleted user's id
-- being reused, which would let an old session cookie open a new account.
CREATE TABLE users (
    user_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name VARCHAR(100) NOT NULL,
    email VARCHAR(100) NOT NULL COLLATE NOCASE UNIQUE,
    password VARCHAR(255) NOT NULL,
    education VARCHAR(150) NOT NULL DEFAULT '',
    career_interest VARCHAR(150) NOT NULL DEFAULT '',
    registration_date DATE NOT NULL DEFAULT (date('now', 'localtime')),
    is_admin INTEGER NOT NULL DEFAULT 0,
    is_guest INTEGER NOT NULL DEFAULT 0,  -- someone using the site without an account
    hours INTEGER NOT NULL DEFAULT 0  -- a week, for the study plan. 0 until they say
);

CREATE TABLE skills (
    skill_id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE,
    skill_name VARCHAR(100) NOT NULL COLLATE NOCASE,
    skill_level VARCHAR(50) NOT NULL CHECK (skill_level IN ('Beginner', 'Intermediate', 'Advanced')),
    source VARCHAR(50) NOT NULL CHECK (source IN ('Manual', 'Resume', 'Course')),
    quizzed INTEGER NOT NULL DEFAULT 0,  -- the highest level passed in the quiz, 1 to 3
    UNIQUE (user_id, skill_name)
);

CREATE TABLE courses (
    course_id INTEGER PRIMARY KEY,
    course_name VARCHAR(150) NOT NULL,
    description TEXT NOT NULL,
    skill_covered VARCHAR(150) NOT NULL COLLATE NOCASE,
    difficulty VARCHAR(50) NOT NULL CHECK (difficulty IN ('Beginner', 'Intermediate', 'Advanced')),
    duration VARCHAR(50) NOT NULL DEFAULT '',
    provider VARCHAR(100) NOT NULL,
    url VARCHAR(300) NOT NULL DEFAULT ''
);

CREATE TABLE job_roles (
    role_id INTEGER PRIMARY KEY,
    role_name VARCHAR(100) NOT NULL COLLATE NOCASE UNIQUE,
    description TEXT NOT NULL DEFAULT ''
);

CREATE TABLE role_skills (
    role_id INTEGER NOT NULL REFERENCES job_roles ON DELETE CASCADE,
    skill_name VARCHAR(100) NOT NULL COLLATE NOCASE,
    required_level VARCHAR(50) NOT NULL CHECK (required_level IN ('Beginner', 'Intermediate', 'Advanced')),
    PRIMARY KEY (role_id, skill_name)
);

CREATE TABLE analyses (
    analysis_id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE,
    role_id INTEGER NOT NULL REFERENCES job_roles ON DELETE CASCADE,
    score INTEGER NOT NULL,
    result TEXT NOT NULL,
    created_at DATETIME NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX analyses_by_user ON analyses (user_id);

-- is_current marks what the latest analysis suggested. Older rows stay as history.
CREATE TABLE recommendations (
    recommendation_id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE,
    course_id INTEGER NOT NULL REFERENCES courses ON DELETE CASCADE,
    missing_skill VARCHAR(100) NOT NULL,
    recommendation_date DATE NOT NULL DEFAULT (date('now', 'localtime')),
    status VARCHAR(50) NOT NULL DEFAULT 'Recommended' CHECK (status IN ('Recommended', 'In progress', 'Completed')),
    is_current INTEGER NOT NULL DEFAULT 1,
    UNIQUE (user_id, course_id)
);

-- What someone has ticked off in their study plan
CREATE TABLE ticks (
    user_id INTEGER NOT NULL REFERENCES users ON DELETE CASCADE,
    skill_name VARCHAR(100) NOT NULL,
    level VARCHAR(50) NOT NULL,
    topic TEXT NOT NULL,
    PRIMARY KEY (user_id, skill_name, level, topic)
);

CREATE TABLE activity_log (
    log_id INTEGER PRIMARY KEY,
    user_id INTEGER,
    action VARCHAR(50) NOT NULL,
    detail TEXT NOT NULL,
    ip VARCHAR(45) NOT NULL,
    created_at DATETIME NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX activity_by_action ON activity_log (action, created_at)
