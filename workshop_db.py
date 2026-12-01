import json
import sqlite3
from contextlib import closing, contextmanager


class WorkshopError(ValueError):
    status = 422


class MissingRecord(WorkshopError):
    status = 404


class Conflict(WorkshopError):
    status = 409


SCHEMA = '''
CREATE TABLE IF NOT EXISTS boards (
    board TEXT PRIMARY KEY NOT NULL,
    draft TEXT NOT NULL,
    sample_key TEXT UNIQUE
);
CREATE TABLE IF NOT EXISTS editions (
    id INTEGER PRIMARY KEY,
    board TEXT NOT NULL REFERENCES boards(board),
    cells TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS editions_board ON editions(board, id);
CREATE TABLE IF NOT EXISTS seams (
    id TEXT PRIMARY KEY NOT NULL,
    edition INTEGER NOT NULL REFERENCES editions(id),
    a_row INTEGER NOT NULL,
    a_column INTEGER NOT NULL,
    b_row INTEGER NOT NULL,
    b_column INTEGER NOT NULL,
    UNIQUE (edition, a_row, a_column, b_row, b_column)
);
CREATE INDEX IF NOT EXISTS seams_edition ON seams(edition, id);
CREATE TABLE IF NOT EXISTS inspections (
    id INTEGER PRIMARY KEY,
    edition INTEGER NOT NULL REFERENCES editions(id),
    members TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fits (
    id INTEGER PRIMARY KEY,
    source INTEGER NOT NULL UNIQUE REFERENCES editions(id),
    target INTEGER NOT NULL UNIQUE REFERENCES editions(id),
    candidates TEXT NOT NULL,
    CHECK (source <> target)
);
CREATE TABLE IF NOT EXISTS observations (
    id INTEGER PRIMARY KEY,
    fit INTEGER NOT NULL REFERENCES fits(id),
    marker TEXT NOT NULL,
    source_cell TEXT NOT NULL,
    target_cell TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS observations_fit ON observations(fit, id);
CREATE TABLE IF NOT EXISTS receipts (
    id INTEGER PRIMARY KEY,
    inspection INTEGER NOT NULL UNIQUE REFERENCES inspections(id),
    board TEXT NOT NULL REFERENCES boards(board),
    source INTEGER NOT NULL REFERENCES editions(id),
    target INTEGER NOT NULL REFERENCES editions(id),
    original_group TEXT NOT NULL,
    target_group TEXT NOT NULL,
    evidence TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS receipts_board ON receipts(board, id);
CREATE TABLE IF NOT EXISTS claims (
    inspection INTEGER PRIMARY KEY REFERENCES inspections(id),
    source INTEGER NOT NULL REFERENCES editions(id),
    original_group TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'refused', 'signed')),
    target_groups TEXT NOT NULL,
    message TEXT NOT NULL,
    receipt INTEGER UNIQUE REFERENCES receipts(id),
    CHECK ((status = 'signed') = (receipt IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY,
    board TEXT NOT NULL REFERENCES boards(board)
);
CREATE INDEX IF NOT EXISTS reports_board ON reports(board, id);
CREATE TABLE IF NOT EXISTS report_members (
    report INTEGER NOT NULL REFERENCES reports(id),
    position INTEGER NOT NULL,
    receipt INTEGER NOT NULL REFERENCES receipts(id),
    PRIMARY KEY (report, position),
    UNIQUE (report, receipt)
);
CREATE TABLE IF NOT EXISTS rework_orders (
    id INTEGER PRIMARY KEY,
    fit INTEGER NOT NULL REFERENCES fits(id),
    kind TEXT NOT NULL CHECK (kind IN ('clip', 'fixed')),
    base_edition INTEGER NOT NULL REFERENCES editions(id),
    seam TEXT NOT NULL,
    clip TEXT,
    policy TEXT NOT NULL DEFAULT 'clip' CHECK (policy IN ('clip', 'located')),
    status TEXT NOT NULL DEFAULT 'reserved' CHECK (status IN ('reserved', 'started', 'finished')),
    start_actual TEXT,
    finish_actual TEXT,
    basis TEXT NOT NULL DEFAULT '{}',
    UNIQUE (fit, seam, clip)
);
CREATE INDEX IF NOT EXISTS rework_orders_fit ON rework_orders(fit, id);
CREATE TABLE IF NOT EXISTS rework_actuals (
    id INTEGER PRIMARY KEY,
    fit INTEGER NOT NULL REFERENCES fits(id),
    order_id INTEGER NOT NULL REFERENCES rework_orders(id),
    phase TEXT NOT NULL CHECK (phase IN ('start', 'finish')),
    seam TEXT NOT NULL,
    position INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS rework_actuals_fit ON rework_actuals(fit, position);
'''


def connect(path):
    db = sqlite3.connect(path, isolation_level=None, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    return db


def initialize_storage(path):
    with closing(connect(path)) as db:
        db.executescript('BEGIN IMMEDIATE;\n' + SCHEMA + '\nCOMMIT;')


@contextmanager
def write_transaction(db):
    if db.in_transaction:
        db.execute('SAVEPOINT workshop_write')
        try:
            yield
        except BaseException:
            db.execute('ROLLBACK TO workshop_write')
            db.execute('RELEASE workshop_write')
            raise
        else:
            db.execute('RELEASE workshop_write')
        return
    db.execute('BEGIN IMMEDIATE')
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def number(prefix, key):
    return f'{prefix}{key}'


def number_id(prefix, value):
    if not isinstance(value, str) or not value.startswith(prefix):
        return None
    digits = value[len(prefix):]
    if not digits or len(digits) > 19 or not digits.isascii() or not digits.isdecimal():
        return None
    key = int(digits)
    if 0 < key <= 2**63 - 1 and str(key) == digits:
        return key
    return None


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
