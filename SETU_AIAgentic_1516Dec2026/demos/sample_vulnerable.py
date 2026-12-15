"""A small deliberately vulnerable file: the test input for the review agent."""
import hashlib
import os
import pickle
import sqlite3

SECRET_KEY = "super-secret-123"


def get_user(name):
    conn = sqlite3.connect("app.db")
    return conn.execute("SELECT * FROM users WHERE name = '" + name + "'").fetchall()


def ping(host):
    return os.system("ping -c 1 " + host)


def load_profile(blob):
    return pickle.loads(blob)


def hash_password(pw):
    return hashlib.md5(pw.encode()).hexdigest()


def read_upload(filename):
    with open("/srv/uploads/" + filename) as f:
        return f.read()


def safe_lookup(uid):
    conn = sqlite3.connect("app.db")
    return conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchall()
