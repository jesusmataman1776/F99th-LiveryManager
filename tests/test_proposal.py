"""Shared uploader and moderator metadata rules."""
import unittest

from proposal import decode_proposal, encode_proposal

META = {
    "aircraft_id": "hornet", "package_id": "fixture", "version": "1.2.3",
    "install_target": "FA-18C_hornet", "name": "Équipe 99", "description": "First line\nSecond line",
}


class ProposalTests(unittest.TestCase):
    def test_proposal_round_trip_preserves_spelling(self):
        self.assertEqual(decode_proposal(encode_proposal(META)), META)

    def test_name_is_required_and_single_line(self):
        for name in ("", " ", "First\nSecond", "First\tSecond", "A" * 121):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "name"):
                encode_proposal({**META, "name": name})

    def test_description_obeys_wire_budget(self):
        with self.assertRaisesRegex(ValueError, "exceeds limit"):
            encode_proposal({**META, "description": "🛩" * 450})
