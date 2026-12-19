import unittest
from auth_policy import member_allowed, publisher_allowed, SKIN_MAKER_ID, MISSION_BUILDER_ID

class PolicyTests(unittest.TestCase):
    def test_skin(self): self.assertTrue(publisher_allowed({"roles":[SKIN_MAKER_ID]}))
    def test_mission(self): self.assertTrue(publisher_allowed({"roles":[MISSION_BUILDER_ID]}))
    def test_both(self): self.assertTrue(publisher_allowed({"roles":[SKIN_MAKER_ID,MISSION_BUILDER_ID]}))
    def test_regular_members(self):
        for roles in ([], ["999"]):
            self.assertTrue(member_allowed({"roles": roles}))
            self.assertFalse(publisher_allowed({"roles": roles}))
    def test_non_member(self): self.assertFalse(member_allowed(None))
    def test_pending(self): self.assertFalse(member_allowed({"roles":[SKIN_MAKER_ID],"pending":True}))
    def test_malformed(self): self.assertFalse(member_allowed({"roles":SKIN_MAKER_ID}))
