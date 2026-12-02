"""Server-side F99th authorization policy. IDs are public identifiers, not secrets."""
GUILD_ID = "302628583455588352"
SKIN_MAKER_ID = "697613792871186442"
MISSION_BUILDER_ID = "579701083459420183"
ALLOWED_ROLES = frozenset((SKIN_MAKER_ID, MISSION_BUILDER_ID))
POLICY = "f99th-skin-maker-or-mission-builder-v1"

def member_allowed(member):
    """Accept only a member object retrieved by the server for GUILD_ID."""
    if not isinstance(member, dict) or member.get("pending") is True:
        return False
    roles = member.get("roles")
    return isinstance(roles, list) and all(isinstance(r, str) for r in roles) and bool(ALLOWED_ROLES.intersection(roles))
