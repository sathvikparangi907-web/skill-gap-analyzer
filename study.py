"""The study plan: what to learn next, week by week."""
from datetime import timedelta

from analysis import LEVELS, RANK, canonical
from guide import GUIDE

# Hours to learn and practise one topic at each level. These are estimates: change them here if they turn out wrong.
TOPIC_HOURS = (3, 5, 8)


def steps(gaps, have):
    """[(skill, rank, the skill it's needed for, or "")] that close the gaps, in an order that can be studied.

    Goes round the job's skills a level at a time, first adding what each one builds on. `have` is {casefolded skill: rank}.
    """
    found, wanted = {}, {g["skill"].casefold(): g["need"] for g in gaps}

    def add(skill, rank, reason=""):
        if rank <= have.get(skill.casefold(), 0) or (skill, rank) in found:
            return
        if rank > 1:
            add(skill, rank - 1, reason)
        else:
            for other, level in GUIDE.get(skill, {}).get("first", {}).items():
                add(other, RANK[level], skill)
        found[skill, rank] = "" if rank <= wanted.get(skill.casefold(), 0) else reason

    for rank in range(1, len(LEVELS) + 1):
        for g in gaps:
            if rank <= g["need"]:
                add(canonical(g["skill"]), rank)
    return [(skill, rank, reason) for (skill, rank), reason in found.items()]


def items(skill, rank, done):
    """[(kind, text, hours)] left to do for one step. `done` holds the (skill, level, text) already ticked off."""
    level, hours = LEVELS[rank - 1], TOPIC_HOURS[rank - 1]
    if skill not in GUIDE:  # one an admin added
        return [("course", f"Follow a {skill} course to {level}", 6 * hours)]
    learn, build, _ = GUIDE[skill][level]
    work = [("learn", topic, hours) for topic in learn] + [("build", build, 2 * hours)]
    return [item for item in work if (skill, level, item[1]) not in done] + [("quiz", f"Take the {level} quiz", 1)]


def weeks(plan, done, hours, today):
    """The plan spread over weeks of this many hours, starting today."""
    found, spent = [], 0
    for skill, rank, reason in plan:
        for kind, text, length in items(skill, rank, done):
            for number in range(spent // hours, (spent + length - 1) // hours + 1):
                if number == len(found):
                    start = today + timedelta(weeks=number)
                    found.append({"start": start, "end": start + timedelta(days=6), "parts": []})
                parts = found[number]["parts"]
                if not parts or (parts[-1]["skill"], parts[-1]["rank"]) != (skill, rank):
                    parts.append({"skill": skill, "rank": rank, "level": LEVELS[rank - 1], "reason": reason, "items": []})
                parts[-1]["items"].append({"kind": kind, "text": text, "again": number > spent // hours})
            spent += length
    return found
