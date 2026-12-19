"""SQLite storage: posts read from the channel, keyword overrides, settings."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import rules

TABS = ("remove", "dup", "unsure", "keep")

# پیامی که یکی از این‌ها را دارد کارش تمام شده و بررسی نمی‌شود (هیچ‌وقت حذف هم نمی‌شود)
DONE_RE = re.compile(r"task\s*\u2705\s*\u2705|task\s*\u274c", re.I)


def is_done(text: str) -> bool:
    return bool(DONE_RE.search((text or "").replace("\ufe0f", "")))


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS posts (
            msg_id   INTEGER PRIMARY KEY,
            name     TEXT, city TEXT, phone TEXT, text TEXT,
            verdict  TEXT,            -- keep | remove | unsure | dup
            reason   TEXT,
            manual   INTEGER,         -- NULL = auto, 1 = delete, 0 = keep (admin override)
            deleted  INTEGER DEFAULT 0  -- 0 = در کانال، 1 = حذف شده، 2 = Task تمام‌شده (بررسی نمی‌شود)
        );
        CREATE INDEX IF NOT EXISTS posts_phone ON posts(phone);
        CREATE TABLE IF NOT EXISTS words (word TEXT PRIMARY KEY, kind TEXT); -- keep|remove|off
        CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
        """)
        self.db.commit()

    # ----------------------------------------------------------- settings
    def get(self, k, default=None):
        r = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return r["v"] if r else default

    def set(self, k, v):
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (k, str(v)))
        self.db.commit()

    # ----------------------------------------------------------- keywords
    def keywords(self):
        keep, remove = set(rules.DEFAULT_KEEP), set(rules.DEFAULT_REMOVE)
        for r in self.db.execute("SELECT word, kind FROM words"):
            keep.discard(r["word"]); remove.discard(r["word"])
            if r["kind"] == "keep":
                keep.add(r["word"])
            elif r["kind"] == "remove":
                remove.add(r["word"])
        return sorted(keep), sorted(remove)

    def set_word(self, word, kind):
        self.db.execute("INSERT OR REPLACE INTO words VALUES (?,?)", (word.strip(), kind))
        self.db.commit()

    # ----------------------------------------------------------- posts
    def add_post(self, msg_id, text):
        """Returns True if the message had a phone number and was saved."""
        parsed = rules.parse_post(text)
        if not parsed:
            return False
        name, city, phone = parsed
        done = 2 if is_done(text) else 0
        self.db.execute(
            """INSERT INTO posts (msg_id, name, city, phone, text, deleted) VALUES (?,?,?,?,?,?)
               ON CONFLICT(msg_id) DO UPDATE SET name=excluded.name, city=excluded.city,
               phone=excluded.phone, text=excluded.text,
               deleted = CASE WHEN posts.deleted = 1 THEN 1 ELSE excluded.deleted END""",
            (msg_id, name, city, phone, text, done))
        return True

    def commit(self):
        self.db.commit()

    def reclassify(self):
        """Run the keyword rules on every post again (admin overrides are kept)."""
        keep, remove = self.keywords()
        seen = set()
        rows = self.db.execute(
            "SELECT msg_id, name, phone, deleted FROM posts ORDER BY msg_id").fetchall()
        for r in rows:
            if r["deleted"] == 2:  # Task تمام‌شده: بررسی نمی‌شود ولی شماره‌اش برای تکراری‌ها حساب است
                seen.add(r["phone"])
                continue
            if r["deleted"]:
                continue
            if r["phone"] in seen:
                verdict, reason = "dup", "شماره تکراری"
            else:
                verdict, reason = rules.classify(r["name"], keep, remove)
            seen.add(r["phone"])
            self.db.execute("UPDATE posts SET verdict=?, reason=? WHERE msg_id=?",
                            (verdict, reason, r["msg_id"]))
        self.db.commit()

    # selected for deletion = admin override, or else verdict remove/dup
    _SEL = "COALESCE(manual, CASE WHEN verdict IN ('remove','dup') THEN 1 ELSE 0 END)"

    def counts(self):
        c = {t: 0 for t in TABS}
        for r in self.db.execute(
                "SELECT verdict, COUNT(*) n FROM posts WHERE deleted=0 GROUP BY verdict"):
            c[r["verdict"]] = r["n"]
        c["selected"] = self.db.execute(
            f"SELECT COUNT(*) FROM posts WHERE deleted=0 AND {self._SEL}=1").fetchone()[0]
        c["deleted"] = self.db.execute(
            "SELECT COUNT(*) FROM posts WHERE deleted=1").fetchone()[0]
        c["done"] = self.db.execute(
            "SELECT COUNT(*) FROM posts WHERE deleted=2").fetchone()[0]
        return c

    def page(self, tab, page, size):
        total = self.db.execute(
            "SELECT COUNT(*) FROM posts WHERE deleted=0 AND verdict=?", (tab,)).fetchone()[0]
        rows = self.db.execute(
            f"""SELECT *, {self._SEL} AS sel FROM posts WHERE deleted=0 AND verdict=?
                ORDER BY msg_id LIMIT ? OFFSET ?""", (tab, size, page * size)).fetchall()
        return rows, total

    def toggle(self, msg_id):
        self.db.execute(f"UPDATE posts SET manual = 1 - {self._SEL} WHERE msg_id=?", (msg_id,))
        self.db.commit()

    def set_selected(self, msg_ids, value: int):
        self.db.executemany("UPDATE posts SET manual=? WHERE msg_id=?",
                            [(value, i) for i in msg_ids])
        self.db.commit()

    def selected(self):
        return self.db.execute(
            f"SELECT * FROM posts WHERE deleted=0 AND {self._SEL}=1 ORDER BY msg_id").fetchall()

    def mark_deleted(self, msg_ids):
        self.db.executemany("UPDATE posts SET deleted=1 WHERE msg_id=?", [(i,) for i in msg_ids])
        self.db.commit()

    def remaining(self):
        return self.db.execute(
            f"SELECT * FROM posts WHERE deleted=0 AND {self._SEL}=0 ORDER BY msg_id").fetchall()

    def max_msg_id(self):
        return self.db.execute("SELECT COALESCE(MAX(msg_id),0) FROM posts").fetchone()[0]
