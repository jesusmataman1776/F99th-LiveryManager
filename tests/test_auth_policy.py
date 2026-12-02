import unittest
from auth_policy import member_allowed, SKIN_MAKER_ID, MISSION_BUILDER_ID

class PolicyTests(unittest.TestCase):
    def test_skin(self): self.assertTrue(member_allowed({"roles":[SKIN_MAKER_ID]}))
    def test_mission(self): self.assertTrue(member_allowed({"roles":[MISSION_BUILDER_ID]}))
    def test_both(self): self.assertTrue(member_allowed({"roles":[SKIN_MAKER_ID,MISSION_BUILDER_ID]}))
    def test_neither(self): self.assertFalse(member_allowed({"roles":["999"]}))
    def test_non_member(self): self.assertFalse(member_allowed(None))
    def test_pending(self): self.assertFalse(member_allowed({"roles":[SKIN_MAKER_ID],"pending":True}))
    def test_malformed(self): self.assertFalse(member_allowed({"roles":SKIN_MAKER_ID}))
