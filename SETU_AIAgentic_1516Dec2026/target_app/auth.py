"""Session-based login check for views."""

from functools import wraps

from flask import abort, session


def login_required(view):
    """Reject the request with 401 unless the session has a logged-in user."""

    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("user_id") is None:
            abort(401)
        return view(*args, **kwargs)

    return wrapped
