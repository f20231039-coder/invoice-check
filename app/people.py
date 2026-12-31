"""Signing in. Anyone may look and run bills, but only a signed-in person may decide, mark as paid or change the limit.

The two accounts are for the demo, so their password is shown on the sign-in box on purpose.
"""
import hashlib
import hmac
import secrets

from fastapi import HTTPException, Request

from app import store

COOKIE = "session"
HOURS = 12


def scramble(password, salt):
    """Passwords are never kept as they are, only in this form, which cannot be turned back."""
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()


def fingerprint(token):
    return hashlib.sha256(token.encode()).hexdigest()


def sign_in(username, password):
    """Returns (name, a secret for the browser's cookie), or None if the username or password is wrong."""
    for person in store.read_csv("people.csv"):
        if person["username"] == username.strip().lower():
            if hmac.compare_digest(scramble(password, person["salt"]), person["password_hash"]):
                token = secrets.token_urlsafe(32)
                store.save_session(fingerprint(token), person["name"], HOURS)
                return person["name"], token
    return None


def sign_out(request: Request):
    store.end_session(fingerprint(request.cookies.get(COOKIE, "")))


def who(request: Request):
    """The signed-in person's name, or None."""
    token = request.cookies.get(COOKIE)
    return store.session_name(fingerprint(token)) if token else None


def signed_in(request: Request):
    """Used by the actions that need a person. The name comes from here, never from what the browser sends."""
    name = who(request)
    if not name:
        raise HTTPException(401, "Sign in to do this.")
    return name
