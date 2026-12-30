"""Tests for due dates.  Run: python -m pytest"""
import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from TuonTa.core import database  # noqa: E402
from TuonTa.core.database import Database  # noqa: E402
from TuonTa.core.transfer import TransferError, export_json, import_json  # noqa: E402

START = date(2026, 12, 30)


class SpacedReviewTests(unittest.TestCase):
    def setUp(self):
        self.db = Database()
        self.deck = self.db.add_deck("Bio")
        self.card = self.db.add_card(self.deck, "Q", "A")
        self.go_to(0)
        self.addCleanup(mock.patch.stopall)

    def go_to(self, day):
        mock.patch.stopall()
        fake = mock.patch.object(database, "date", wraps=date).start()
        fake.today.return_value = START + timedelta(days=day)

    def due(self):
        return [r["id"] for r in self.db.review_queue(self.deck, due_only=True)]

    def test_known_cards_wait_longer_each_time(self):
        day = 0
        for wait in (1, 3, 7, 14, 14):
            self.assertEqual(self.due(), [self.card])
            self.db.record_review(self.card, True)
            self.go_to(day + wait - 1)
            self.assertEqual(self.due(), [], f"came back before {wait} days")
            day += wait
            self.go_to(day)
        self.assertEqual(self.due(), [self.card])

    def test_a_missed_card_stays_due_today(self):
        self.db.record_review(self.card, True)
        self.go_to(1)
        self.db.record_review(self.card, False)
        self.assertEqual(self.due(), [self.card])
        self.assertEqual(self.db.list_cards()[0]["box"], 1)

    def test_a_card_missed_a_day_late_is_still_due(self):
        self.db.record_review(self.card, True)
        self.go_to(40)
        self.assertEqual(self.db.due_count(), 1)

    def test_early_practice_does_not_push_a_known_card_away(self):
        self.db.record_review(self.card, True)
        before = self.db.list_cards()[0]
        self.db.record_review(self.card, True, practice=True)
        after = self.db.list_cards()[0]
        self.assertEqual((after["box"], after["due_on"], after["seen"]), (before["box"], before["due_on"], 2))
        self.db.record_review(self.card, False, practice=True)
        self.assertEqual(self.due(), [self.card])

    def test_next_due_counts_the_nearest_day_for_a_deck(self):
        self.assertIsNone(self.db.next_due())
        other = self.db.add_card(self.db.add_deck("Math"), "1+1", "2")
        self.db.record_review(self.card, True)
        self.db.record_review(self.card, True)
        self.db.record_review(other, True)
        self.assertEqual(self.db.next_due(), (START + timedelta(days=1), 1))
        self.assertEqual(self.db.next_due(self.deck), (START + timedelta(days=3), 1))
        self.assertEqual(self.db.stats()["due"], 0)

    def test_older_library_gets_due_dates_and_keeps_its_cards(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "old.db"
            conn = sqlite3.connect(path)
            conn.executescript(database.SCHEMA.replace(",\n    due_on TEXT", ""))
            conn.execute("INSERT INTO decks VALUES (1, 'Bio', '2026-01-01')")
            conn.executemany(
                "INSERT INTO cards(deck_id, front, back, box, seen, created_at, last_reviewed) VALUES (1,?,'A',?,1,'2026-01-01',?)",
                [("waiting", 4, "2026-12-29T21:00:00"), ("overdue", 2, "2026-12-01T21:00:00"), ("new", 1, None)])
            conn.commit()
            conn.close()
            for _ in range(2):  # opening it again must change nothing
                db = Database(path)
                cards = {r["front"]: r["due_on"] for r in db.list_cards()}
                self.assertEqual(cards, {"waiting": "2027-01-05", "overdue": "2026-12-02", "new": None})
                self.assertEqual({r["front"] for r in db.review_queue(due_only=True)}, {"overdue", "new"})
                db.close()

    def test_due_dates_survive_a_backup_and_old_backups_still_load(self):
        mock.patch.stopall()
        self.db.record_review(self.card, True)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "backup.json"
            export_json(self.db, path)

            def load(change=lambda card: None):
                data = json.loads(path.read_text(encoding="utf-8"))
                change(data["decks"][0]["cards"][0])
                copy = Path(folder) / "copy.json"
                copy.write_text(json.dumps(data), encoding="utf-8")
                db = Database()
                import_json(db, copy)
                return db.list_cards()[0]["due_on"]

            self.assertEqual(load(), (date.today() + timedelta(days=1)).isoformat())
            self.assertIsNone(load(lambda c: c.pop("due_on")))
            self.assertEqual(load(lambda c: c.update(due_on="9999-01-01")), (date.today() + timedelta(days=14)).isoformat())
            for bad in ("soon", 5):
                with self.assertRaises(TransferError):
                    load(lambda c: c.update(due_on=bad))


if __name__ == "__main__":
    unittest.main()
