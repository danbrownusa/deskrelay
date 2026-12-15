"""SQLite action store: the mock Jira ticket R-17 and the corrections ledger.

Separate from Cognee on purpose: memory holds what the firm learned, this holds what
was done about it. Every statement is parameterized. A correction's ticket action is a
row keyed by the correction's ``record_id`` with a ``pending`` or ``committed`` state,
and it is applied to the ticket in the same transaction that marks it committed, so
running it again (a retry after Cognee failed) cannot update the ticket twice.
"""

from __future__ import annotations

import contextlib
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable, Iterator

from deskrelay.edgar_seed import cached_story

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    id TEXT PRIMARY KEY,
    org TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL,
    proposed_total_m INTEGER NOT NULL,
    reconciled_total_m INTEGER NOT NULL,
    corrected_total_m INTEGER,
    notes TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS corrections (
    record_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    org TEXT NOT NULL,
    ticket_id TEXT NOT NULL,
    text TEXT NOT NULL,
    share TEXT NOT NULL,
    dataset TEXT NOT NULL,
    review_code TEXT NOT NULL,
    document TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    memory_state TEXT NOT NULL DEFAULT 'pending',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    remembered_at REAL
);
CREATE TABLE IF NOT EXISTS ticket_actions (
    record_id TEXT PRIMARY KEY,
    ticket_id TEXT NOT NULL,
    state TEXT NOT NULL,
    note TEXT NOT NULL,
    corrected_total_m INTEGER NOT NULL,
    created_at REAL NOT NULL,
    committed_at REAL
);
"""

INDEXING, REMEMBERED, FAILED = "indexing", "remembered", "failed"
PENDING, COMMITTED = "pending", "committed"
MEMORY_PENDING, MEMORY_WRITTEN = "pending", "written"


def default_tickets() -> tuple[dict[str, Any], ...]:
    """The mock Jira ticket R-17, with its totals taken from the cached EDGAR facts.

    ``proposed_total_m`` is the model draft's double count and ``reconciled_total_m``
    is the filing's figure an approval restores. Empty until the facts have been
    fetched once: no ticket is ever seeded with numbers that did not come from a filing.
    """
    story = cached_story()
    return (story.ticket_seed(),) if story is not None else ()


class Store:
    def __init__(self, path: Path, tickets: Iterable[dict[str, Any]] | None = None) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.executescript(SCHEMA)
            db.commit()
        finally:
            db.close()
        with self._tx() as tx:
            if tx.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0:
                self._seed_tickets(tx, default_tickets() if tickets is None else tickets)

    @contextlib.contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        """One immediate transaction: committed on success, rolled back on any error."""
        with self._lock:
            db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
            db.row_factory = sqlite3.Row
            try:
                db.execute("BEGIN IMMEDIATE")
                try:
                    yield db
                except BaseException:
                    db.execute("ROLLBACK")
                    raise
                db.execute("COMMIT")
            finally:
                db.close()

    @staticmethod
    def _seed_tickets(tx: sqlite3.Connection, tickets: Iterable[dict[str, Any]]) -> None:
        for ticket in tickets:
            tx.execute(
                "INSERT OR REPLACE INTO tickets "
                "(id, org, title, status, proposed_total_m, reconciled_total_m, "
                "corrected_total_m, notes) VALUES (?, ?, ?, ?, ?, ?, NULL, ?)",
                (
                    ticket["id"],
                    ticket["org"],
                    ticket["title"],
                    ticket["status"],
                    ticket["proposed_total_m"],
                    ticket["reconciled_total_m"],
                    ticket["notes"],
                ),
            )

    def reset(self, tickets: Iterable[dict[str, Any]] | None = None) -> None:
        """Back to the demo baseline: R-17 open, no corrections, no ticket actions.

        ``tickets`` are the rows to seed (a reseed passes the freshly fetched story's);
        by default they come from the cached EDGAR facts.
        """
        seed = list(default_tickets() if tickets is None else tickets)
        with self._tx() as tx:
            tx.execute("DELETE FROM ticket_actions")
            tx.execute("DELETE FROM corrections")
            tx.execute("DELETE FROM tickets")
            self._seed_tickets(tx, seed)

    # -- tickets -----------------------------------------------------------------

    def ticket_row(self, ticket_id: str, org: str) -> dict[str, Any] | None:
        """The ticket as stored, or None when ``org`` has no ticket of that id."""
        with self._tx() as tx:
            row = tx.execute(
                "SELECT * FROM tickets WHERE id = ? AND org = ?", (ticket_id, org)
            ).fetchone()
        return dict(row) if row else None

    def get_ticket(self, ticket_id: str, org: str) -> dict[str, Any] | None:
        """The ticket in the API contract's shape."""
        row = self.ticket_row(ticket_id, org)
        if row is None:
            return None
        ticket = {
            "id": row["id"],
            "title": row["title"],
            "status": row["status"],
            "proposed_total_m": row["proposed_total_m"],
            "notes": row["notes"],
        }
        if row["corrected_total_m"] is not None:
            ticket["corrected_total_m"] = row["corrected_total_m"]
        return ticket

    # -- corrections ---------------------------------------------------------------

    def create_correction(
        self,
        *,
        record_id: str,
        user_id: str,
        org: str,
        ticket_id: str,
        text: str,
        share: str,
        dataset: str,
        review_code: str,
        document: str,
        ticket_note: str | None,
        corrected_total_m: int,
    ) -> None:
        """Record the correction and, when it carries one, its pending ticket action."""
        now = time.time()
        with self._tx() as tx:
            tx.execute(
                "INSERT INTO corrections (record_id, user_id, org, ticket_id, text, share, "
                "dataset, review_code, document, status, memory_state, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    record_id,
                    user_id,
                    org,
                    ticket_id,
                    text,
                    share,
                    dataset,
                    review_code,
                    document,
                    INDEXING,
                    MEMORY_PENDING,
                    now,
                    now,
                ),
            )
            if ticket_note is not None:
                tx.execute(
                    "INSERT INTO ticket_actions (record_id, ticket_id, state, note, "
                    "corrected_total_m, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (record_id, ticket_id, PENDING, ticket_note, corrected_total_m, now),
                )

    def commit_ticket_action(self, record_id: str) -> bool:
        """Apply the correction's ticket action once; True only when this call applied it.

        The ticket update and the pending -> committed flip share one transaction, so a
        second call finds the action committed and changes nothing.
        """
        with self._tx() as tx:
            action = tx.execute(
                "SELECT * FROM ticket_actions WHERE record_id = ?", (record_id,)
            ).fetchone()
            if action is None or action["state"] != PENDING:
                return False
            tx.execute(
                "UPDATE tickets SET status = ?, corrected_total_m = ?, "
                "notes = notes || char(10) || ? WHERE id = ?",
                ("approved", action["corrected_total_m"], action["note"], action["ticket_id"]),
            )
            tx.execute(
                "UPDATE ticket_actions SET state = ?, committed_at = ? WHERE record_id = ?",
                (COMMITTED, time.time(), record_id),
            )
            return True

    def ticket_action_state(self, record_id: str) -> str | None:
        with self._tx() as tx:
            row = tx.execute(
                "SELECT state FROM ticket_actions WHERE record_id = ?", (record_id,)
            ).fetchone()
        return row["state"] if row else None

    def get_correction(self, record_id: str) -> dict[str, Any] | None:
        with self._tx() as tx:
            row = tx.execute(
                "SELECT * FROM corrections WHERE record_id = ?", (record_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_corrections(self, user_id: str, org: str) -> list[dict[str, Any]]:
        """Corrections ``user_id`` may see: the firm's shared ones and their own private ones."""
        with self._tx() as tx:
            rows = tx.execute(
                "SELECT * FROM corrections WHERE (share = 'org' AND org = ?) "
                "OR (share = 'private' AND user_id = ?) ORDER BY created_at",
                (org, user_id),
            ).fetchall()
        return [dict(row) for row in rows]

    def set_memory_written(self, record_id: str) -> None:
        with self._tx() as tx:
            tx.execute(
                "UPDATE corrections SET memory_state = ?, updated_at = ? WHERE record_id = ?",
                (MEMORY_WRITTEN, time.time(), record_id),
            )

    def set_status(self, record_id: str, status: str, error: str | None = None) -> None:
        now = time.time()
        with self._tx() as tx:
            tx.execute(
                "UPDATE corrections SET status = ?, error = ?, updated_at = ?, "
                "remembered_at = CASE WHEN ? = 'remembered' THEN ? ELSE remembered_at END "
                "WHERE record_id = ?",
                (status, error, now, status, now, record_id),
            )
