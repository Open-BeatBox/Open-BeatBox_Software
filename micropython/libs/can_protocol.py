"""Beatbox CAN identifier and command helpers.

Identifier layout (11-bit standard CAN):
- bits 10..8: priority (3 bits)
- bits 7..4: module ID (4 bits)
- bits 3..2: message type (2 bits)
- bits 1..0: command/sub-command (2 bits)
"""

PRIORITY_MASK = 0x07
MODULE_ID_MASK = 0x0F
MESSAGE_TYPE_MASK = 0x03
COMMAND_MASK = 0x03

PRIO_SHIFT = 0x8
MODULE_ID_SHIFT = 0x4
MSG_TYPE_SHIFT = 0x2

# Group ordering must match modules/lighting.py CHANNEL_GROUPS.
LIGHTING_GROUPS = ("IR", "RED", "WHITE")


class Priority:
    ERROR = 0b000
    CONTROL = 0b001
    EVENT = 0b010
    STATUS = 0b011
    TELEMETRY = 0b100


class MessageType:
    REQUEST_COMMON = 0b00
    RESPONSE_COMMON = 0b01
    REQUEST_MODULE = 0b10
    RESPONSE_MODULE = 0b11

    @classmethod
    def is_request(cls, msg_type):
        return msg_type in (cls.REQUEST_COMMON, cls.REQUEST_MODULE)

    @classmethod
    def is_response(cls, msg_type):
        return msg_type in (cls.RESPONSE_COMMON, cls.RESPONSE_MODULE)


class CommonCommand:
    SCAN = 0x0
    GET_STATUS = 0x1
    ERROR = 0x2
    RESET = 0x3


class GenericCommand:
    TOGGLE_CAN_LED = 0x0
    USER_BUTTON_EVENT = 0x1


class NosepokeCommand:
    GET_BEAM_STATUS = 0x0
    BEAM_EVENT = 0x1


class ScreenCommand:
    DISPLAY_PATTERN = 0x0
    TOUCH_EVENT = 0x1


class LightingCommand:
    SET_DUTY = 0x0
    GET_DUTY = 0x1
    TURN_ON = 0x2
    TURN_OFF = 0x3


class FeederCommand:
    # requests (TYPE=10)
    GET_REWARD_STATUS = 0x0
    REQUEST_REWARD = 0x1     # autonomous: feeder runs its own retry loop
    REWARD_ON = 0x2          # direct motor control, V2-style
    REWARD_OFF = 0x3
    # responses (TYPE=11) - separate namespace, values may overlap requests
    REWARD_STATUS = 0x0      # payload: state:uint8, 1 = pellet present


class IRBarrierCommand:
    GET_BARRIER_STATUS = 0x0
    BARRIER_EVENT = 0x1


class BenchCommand:
    """Bench traffic, only present when bench mode is on (doc/bench_design.md).

    Requests: sent by MAIN only, module field = BENCH, TYPE=10,
              payload[0] = target module id (BROADCAST = every node).
    Replies:  sent on the replying node's OWN module id, TYPE=11, CMD=REPLY,
              so concurrent replies never share an identifier.
              REPLY is therefore reserved in every module's response namespace.
    """
    # requests (module = BENCH)
    PING = 0x0
    CTRL = 0x1
    INJECT = 0x2
    # responses (module = sender)
    REPLY = 0x3


# Module registry for seamless ID, ID_NAME, CAN_ID conversion
class ModuleMap:
    _entries = [
        ("GENERIC", 0x0),
        ("MAIN", 0x1),
        ("FEEDER", 0x2),
        ("NOSEPOKE", 0x3),
        ("SCREEN_LEFT", 0x4),
        ("SCREEN_RIGHT", 0x5),
        ("LIGHTING", 0x6),
        ("IR_BARRIER", 0x7),
        ("BENCH", 0xE),  # bench traffic only (MAIN -> nodes requests)
        ("BROADCAST", 0xF),
    ]
    name_to_id = {name: mid for name, mid in _entries}
    id_to_name = {mid: name for name, mid in _entries}
    BROADCAST_ID = name_to_id["BROADCAST"]
    BENCH_ID = name_to_id["BENCH"]

    @classmethod
    def get_id(cls, value):
        if isinstance(value, int):
            if value in cls.id_to_name:
                return value
        elif isinstance(value, str):
            return cls.name_to_id.get(value)
        return None

    @classmethod
    def get_name(cls, value):
        if isinstance(value, int):
            if value in cls.id_to_name:
                return cls.id_to_name[value]
        elif isinstance(value, str):
            if value in cls.name_to_id:
                return value
        return None

    @classmethod
    def build_can_id(cls, module, priority, msg_type, command):
        module_id = cls.get_id(module)
        if module_id is None:
            return None
        return build_identifier(priority=priority, module_id=module_id,
                                msg_type=msg_type, command=command)


def build_identifier(priority, module_id, msg_type, command):
    # CMD is 2 bits: masking silently aliases 0x4 onto 0x0, so fail loudly.
    if command > COMMAND_MASK:
        raise ValueError("command 0x%X exceeds the 2-bit CMD field" % command)
    if module_id > MODULE_ID_MASK:
        raise ValueError("module 0x%X exceeds the 4-bit MODULE field" % module_id)
    priority_bits = priority & PRIORITY_MASK
    module_nibble = module_id & MODULE_ID_MASK
    msg_bits = msg_type & MESSAGE_TYPE_MASK
    cmd_nibble = command & COMMAND_MASK
    return ((priority_bits << PRIO_SHIFT)
            | (module_nibble << MODULE_ID_SHIFT)
            | (msg_bits << MSG_TYPE_SHIFT)
            | cmd_nibble)


def parse_identifier(can_id):
    return (
        (can_id >> 8) & PRIORITY_MASK,
        (can_id >> 4) & MODULE_ID_MASK,
        (can_id >> 2) & MESSAGE_TYPE_MASK,
        can_id & COMMAND_MASK,
    )


def normalize_payload(payload):
    if payload is None:
        return bytearray()
    if isinstance(payload, bytearray):
        out = payload
    elif isinstance(payload, bytes):
        out = bytearray(payload)
    else:
        out = bytearray(payload)
    if len(out) > 8:
        raise ValueError("CAN payload must be <= 8 bytes")
    return out