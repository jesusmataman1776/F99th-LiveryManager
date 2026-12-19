"""Server-side F99th authorization policy. IDs are public identifiers, not secrets."""
GUILD_ID = "302628583455588352"
SKIN_MAKER_ID = "697613792871186442"
MISSION_BUILDER_ID = "579701083459420183"
ALLOWED_ROLES = frozenset((SKIN_MAKER_ID, MISSION_BUILDER_ID))
POLICY = "f99th-member-publisher-v2"

def member_allowed(member):
    """Accept only a member object retrieved by the server for GUILD_ID."""
    if not isinstance(member, dict) or member.get("pending", False) is not False:
        return False
    roles = member.get("roles")
    return isinstance(roles, list) and all(isinstance(r, str) for r in roles)


def publisher_allowed(member):
    return member_allowed(member) and bool(ALLOWED_ROLES.intersection(member["roles"]))
