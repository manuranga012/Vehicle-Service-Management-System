"""SQLite connection management for the Vehicle Service Management System."""

import os
import sqlite3
from flask import current_app, g


def create_connection(db_path):
    """Create a SQLite connection with foreign keys enabled and Row factory."""
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def get_db():
    """Return the per-request SQLite connection from Flask's `g`."""
    if "db" not in g:
        g.db = create_connection(current_app.config["DATABASE_PATH"])
    return g.db


def close_db(exception=None):
    """Close the per-request SQLite connection at teardown."""
    db = g.pop("db", None)
    if db is not None:
        db.close()
