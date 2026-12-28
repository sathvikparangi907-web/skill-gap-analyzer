"""Checks on submitted form values, shared by the user and admin pages."""
import re

from flask import request

from analysis import LEVELS, canonical


class Invalid(Exception):
    """A value the user has to fix. The message is shown to them."""


def field(name, label, limit=150, required=True):
    value = " ".join(request.form.get(name, "").split())
    if required and not value:
        raise Invalid(f"Enter {label}.")
    if len(value) > limit:
        raise Invalid(f"Keep {label} to {limit} characters or fewer.")
    return value


def email_field():
    email = field("email", "an email address", 100)
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise Invalid("Enter a full email address, like name@example.com.")
    return email


def skill_rows(names, levels):
    """[(skill, level)] from repeated name and level inputs, skipping blank rows."""
    found = {}
    for name, level in zip(names, levels):
        name = canonical(name)
        if not name:
            continue
        if len(name) > 100:
            raise Invalid("Keep skill names to 100 characters or fewer.")
        if level not in LEVELS:
            raise Invalid(f"Choose a level for {name}.")
        found[name.casefold()] = (name, level)
    return list(found.values())
