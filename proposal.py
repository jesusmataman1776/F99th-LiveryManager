"""Bounded metadata shared by the Publisher, upload broker, and moderator."""
import base64
import json
import re
import unicodedata

from installer import component, version

MAX_PROPOSAL = 1800
FIELDS = {"aircraft_id", "package_id", "version", "install_target", "name", "description"}


def validate_proposal(metadata):
    if not isinstance(metadata, dict) or set(metadata) != FIELDS:
        raise ValueError("Invalid release proposal fields")
    for field, limit in (("aircraft_id", 120), ("package_id", 120), ("version", 120),
                         ("install_target", 120), ("name", 120), ("description", 500)):
        value = metadata[field]
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise ValueError(f"Invalid release proposal {field}")
        allowed_controls = "\n\t" if field == "description" else ""
        if any(unicodedata.category(char) in {"Cc", "Cf", "Cs", "Zl", "Zp"}
               and char not in allowed_controls for char in value):
            raise ValueError(f"Invalid characters in release proposal {field}")
    for field in ("aircraft_id", "package_id"):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", metadata[field]):
            raise ValueError(f"Invalid release proposal {field}")
    version(metadata["version"])
    component(metadata["install_target"])
    _proposal_bytes(metadata)
    return metadata


def _proposal_bytes(metadata):
    raw = json.dumps(metadata, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > MAX_PROPOSAL:
        raise ValueError("Release proposal exceeds limit")
    return raw


def encode_proposal(metadata):
    return base64.b64encode(_proposal_bytes(validate_proposal(metadata))).decode("ascii")


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate release proposal field")
    return result


def decode_proposal(encoded):
    if len(encoded) > (MAX_PROPOSAL + 2) // 3 * 4:
        raise ValueError("Release proposal exceeds limit")
    raw = base64.b64decode(encoded, validate=True)
    if len(raw) > MAX_PROPOSAL:
        raise ValueError("Release proposal exceeds limit")
    return validate_proposal(json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object))
