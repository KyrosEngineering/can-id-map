"""Load and validate a CAN message map.

One YAML file is the source of truth for the IDs, the dispatch table and the
protocol document. If they can't disagree, they don't.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

C_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

STANDARD_ID_MAX = 0x7FF
EXTENDED_ID_MAX = 0x1FFFFFFF

#: Classic CAN carries 0-8 bytes. CAN FD adds these discrete sizes.
CLASSIC_LENGTHS = frozenset(range(0, 9))
FD_LENGTHS = frozenset({0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64})

SIGNED_TYPES = frozenset({"signed", "int"})
UNSIGNED_TYPES = frozenset({"unsigned", "uint", "bool", "enum"})
KNOWN_TYPES = SIGNED_TYPES | UNSIGNED_TYPES | frozenset({"float"})


class SpecError(ValueError):
    """The spec file is malformed or self-contradictory."""


@dataclass
class Signal:
    name: str
    start_bit: int
    length: int
    type: str = "unsigned"
    scale: float = 1.0
    offset: float = 0.0
    unit: str = ""
    description: str = ""

    @property
    def end_bit(self) -> int:
        """Exclusive."""
        return self.start_bit + self.length

    @property
    def is_signed(self) -> bool:
        return self.type in SIGNED_TYPES

    @property
    def c_type(self) -> str:
        if self.type == "float":
            return "float"
        width = 8 if self.length <= 8 else 16 if self.length <= 16 else \
                32 if self.length <= 32 else 64
        return f"{'int' if self.is_signed else 'uint'}{width}_t"


@dataclass
class Message:
    name: str
    id: int
    dlc: int
    extended: bool = False
    sender: str = ""
    period_ms: int = 0
    description: str = ""
    signals: list = field(default_factory=list)

    @property
    def const_name(self) -> str:
        return self.name.upper()

    @property
    def id_hex(self) -> str:
        return f"0x{self.id:08X}" if self.extended else f"0x{self.id:03X}"


@dataclass
class Spec:
    name: str = "can"
    prefix: str = "CAN"
    fd: bool = False
    default_extended: bool = False
    messages: list = field(default_factory=list)

    @property
    def guard(self) -> str:
        return f"{self.prefix.upper()}_CAN_IDS_H"


def _require(condition, message):
    if not condition:
        raise SpecError(message)


def _as_int(value, where: str) -> int:
    """Accept 0x100, '0x100', 256, '256'."""
    if isinstance(value, bool):
        raise SpecError(f"{where}: expected a number, got a boolean")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value, 0)
        except ValueError as exc:
            raise SpecError(f"{where}: '{value}' is not a number") from exc
    raise SpecError(f"{where}: expected a number, got {type(value).__name__}")


def _parse_signal(raw, where: str) -> Signal:
    _require(isinstance(raw, dict), f"{where}: each signal must be a mapping")
    name = raw.get("name")
    _require(name, f"{where}: signal is missing 'name'")
    _require(C_IDENTIFIER.match(str(name)),
             f"{where}: signal name '{name}' is not a valid C identifier")

    for key in ("start_bit", "length"):
        _require(key in raw, f"{where}.{name}: missing '{key}'")

    start_bit = _as_int(raw["start_bit"], f"{where}.{name}.start_bit")
    length = _as_int(raw["length"], f"{where}.{name}.length")
    _require(start_bit >= 0, f"{where}.{name}: start_bit must not be negative")
    _require(length >= 1, f"{where}.{name}: length must be at least 1")

    sig_type = str(raw.get("type", "unsigned")).lower()
    _require(sig_type in KNOWN_TYPES,
             f"{where}.{name}: unknown type '{sig_type}'. "
             f"Use one of: {', '.join(sorted(KNOWN_TYPES))}")

    return Signal(
        name=str(name),
        start_bit=start_bit,
        length=length,
        type=sig_type,
        scale=float(raw.get("scale", 1.0)),
        offset=float(raw.get("offset", 0.0)),
        unit=str(raw.get("unit", "")),
        description=str(raw.get("description", "")),
    )


def _parse_message(raw, spec: Spec, index: int) -> Message:
    where = f"messages[{index}]"
    _require(isinstance(raw, dict), f"{where}: each message must be a mapping")

    name = raw.get("name")
    _require(name, f"{where}: missing 'name'")
    _require(C_IDENTIFIER.match(str(name)),
             f"{where}: message name '{name}' is not a valid C identifier")
    where = f"message '{name}'"

    _require("id" in raw, f"{where}: missing 'id'")
    msg_id = _as_int(raw["id"], f"{where}.id")
    extended = bool(raw.get("extended", spec.default_extended))

    limit = EXTENDED_ID_MAX if extended else STANDARD_ID_MAX
    kind = "an extended (29-bit)" if extended else "a standard (11-bit)"
    _require(0 <= msg_id <= limit,
             f"{where}: id 0x{msg_id:X} is out of range for {kind} identifier "
             f"(max 0x{limit:X}).")

    _require("dlc" in raw, f"{where}: missing 'dlc'")
    dlc = _as_int(raw["dlc"], f"{where}.dlc")
    allowed = FD_LENGTHS if spec.fd else CLASSIC_LENGTHS
    _require(dlc in allowed,
             f"{where}: dlc {dlc} is not a valid "
             f"{'CAN FD' if spec.fd else 'classic CAN'} length. "
             f"Allowed: {sorted(allowed)}.")

    signals = [_parse_signal(s, where) for s in (raw.get("signals") or [])]

    seen = {}
    for signal in signals:
        _require(signal.name not in seen,
                 f"{where}: duplicate signal name '{signal.name}'")
        seen[signal.name] = signal
        _require(signal.end_bit <= dlc * 8,
                 f"{where}.{signal.name}: occupies bits "
                 f"{signal.start_bit}..{signal.end_bit - 1} but the message is only "
                 f"{dlc} bytes ({dlc * 8} bits).")

    ordered = sorted(signals, key=lambda s: s.start_bit)
    for previous, current in zip(ordered, ordered[1:]):
        _require(current.start_bit >= previous.end_bit,
                 f"{where}: signals '{previous.name}' and '{current.name}' overlap "
                 f"(bits {previous.start_bit}..{previous.end_bit - 1} and "
                 f"{current.start_bit}..{current.end_bit - 1}).")

    return Message(
        name=str(name),
        id=msg_id,
        dlc=dlc,
        extended=extended,
        sender=str(raw.get("sender", "")),
        period_ms=_as_int(raw.get("period_ms", 0), f"{where}.period_ms"),
        description=str(raw.get("description", "")),
        signals=signals,
    )


def parse_spec(text: str) -> Spec:
    """Parse and fully validate a message map."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise SpecError(f"invalid YAML: {exc}") from exc

    _require(isinstance(data, dict), "the spec must be a YAML mapping")

    bus = data.get("bus") or {}
    _require(isinstance(bus, dict), "'bus' must be a mapping")

    prefix = str(bus.get("prefix", "CAN"))
    _require(C_IDENTIFIER.match(prefix),
             f"bus.prefix '{prefix}' is not a valid C identifier")

    id_format = str(bus.get("id_format", "standard")).lower()
    _require(id_format in ("standard", "extended"),
             "bus.id_format must be 'standard' or 'extended'")

    spec = Spec(
        name=str(bus.get("name", "can")),
        prefix=prefix,
        fd=bool(bus.get("fd", False)),
        default_extended=(id_format == "extended"),
    )

    raw_messages = data.get("messages")
    _require(isinstance(raw_messages, list) and raw_messages,
             "'messages' must be a non-empty list")

    spec.messages = [_parse_message(m, spec, i) for i, m in enumerate(raw_messages)]

    by_id = {}
    by_name = {}
    for message in spec.messages:
        key = (message.id, message.extended)
        _require(key not in by_id,
                 f"duplicate CAN id {message.id_hex}: used by both "
                 f"'{by_id.get(key)}' and '{message.name}'")
        by_id[key] = message.name

        _require(message.name not in by_name,
                 f"duplicate message name '{message.name}'")
        by_name[message.name] = message

    spec.messages.sort(key=lambda m: (m.extended, m.id))
    return spec


def load_spec(path) -> Spec:
    return parse_spec(Path(path).read_text(encoding="utf-8"))
