"""Persistent per-board identity stored in a JSON file on the board filesystem.

The identity is written once when a board is provisioned and is read at boot by
``main.py`` to decide which module code to run.  Keeping it in an inert JSON file
(instead of a ``.py`` config) means a malformed identity can never break the boot
import chain.

Schema::

    {"role": "SCREEN_RIGHT", "entry": "screenmodule", "instance": 0, "schema": 1}
"""

import json

DEFAULT_PATH = "board_id.json"
SCHEMA_VERSION = 1


class BoardIdError(Exception):
    """Raised when the identity file is missing or malformed."""


class BoardId:
    __slots__ = ("role", "entry", "instance", "schema")

    def __init__(self, role, entry, instance=0, schema=SCHEMA_VERSION):
        self.role = role
        self.entry = entry
        self.instance = instance
        self.schema = schema

    def to_dict(self):
        return {
            "role": self.role,
            "entry": self.entry,
            "instance": self.instance,
            "schema": self.schema,
        }

    def describe(self):
        return "role={} entry={} instance={} schema={}".format(
            self.role, self.entry, self.instance, self.schema
        )

    def __eq__(self, other):
        if not isinstance(other, BoardId):
            return NotImplemented
        return self.to_dict() == other.to_dict()

    def __repr__(self):
        return "BoardId({})".format(self.describe())


def _require_text(payload, key):
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise BoardIdError("field '{}' must be a non-empty string".format(key))
    return value


def from_dict(payload):
    """Validate a decoded mapping and build a :class:`BoardId`."""
    if not isinstance(payload, dict):
        raise BoardIdError("identity must be a JSON object")

    role = _require_text(payload, "role")
    entry = _require_text(payload, "entry")

    instance = payload.get("instance", 0)
    if isinstance(instance, bool) or not isinstance(instance, int) or instance < 0:
        raise BoardIdError("field 'instance' must be a non-negative integer")

    schema = payload.get("schema", SCHEMA_VERSION)
    if isinstance(schema, bool) or not isinstance(schema, int):
        raise BoardIdError("field 'schema' must be an integer")
    if schema > SCHEMA_VERSION:
        raise BoardIdError(
            "identity schema {} is newer than supported {}".format(schema, SCHEMA_VERSION)
        )

    return BoardId(role=role, entry=entry, instance=instance, schema=schema)


def loads(text):
    """Parse identity JSON text."""
    try:
        payload = json.loads(text)
    except (ValueError, TypeError) as exc:
        raise BoardIdError("invalid JSON: {}".format(exc))
    return from_dict(payload)


def dumps(board_id):
    """Serialise a :class:`BoardId` to JSON text (trailing newline included)."""
    return json.dumps(board_id.to_dict()) + "\n"


def load(path=DEFAULT_PATH):
    """Read the identity file from the filesystem."""
    try:
        with open(path, "r") as handle:
            text = handle.read()
    except OSError:
        raise BoardIdError("identity file '{}' not found".format(path))
    return loads(text)


def save(path=DEFAULT_PATH, role=None, entry=None, instance=0):
    """Write an identity file and return the stored :class:`BoardId`."""
    board_id = from_dict(
        {"role": role, "entry": entry, "instance": instance, "schema": SCHEMA_VERSION}
    )
    with open(path, "w") as handle:
        handle.write(dumps(board_id))
    return board_id


def describe(path=DEFAULT_PATH):
    """Human readable one-liner for the stored identity, or the reason it is absent."""
    try:
        return load(path).describe()
    except BoardIdError as exc:
        return "unavailable ({})".format(exc)
