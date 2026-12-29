import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import quota


class QuotaDatabaseTest(unittest.TestCase):
    def test_key_scoped_shared_reset_can_only_move_later_and_expires(self):
        route = "ark-agent-plan"
        original = quota.account_key(route, {"VOLCENGINE_API_KEY":"first-synthetic-key"})
        alternate = quota.account_key(route, {"VOLCENGINE_API_KEY":"second-synthetic-key"})
        with tempfile.TemporaryDirectory() as temp:
            db = Path(temp) / "provider.sqlite"
            self.assertIsNone(quota.read(db, original, 140))
            quota.remember(db, original, 200, 140)
            quota.remember(db, original, 195, 150)
            self.assertEqual(quota.read(db, original, 160), 200)
            self.assertIsNone(quota.read(db, alternate, 160))
            self.assertIsNone(quota.read(db, original, 200))
            self.assertNotIn(b"first-synthetic-key", db.read_bytes())
