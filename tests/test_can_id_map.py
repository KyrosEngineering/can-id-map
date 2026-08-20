"""Tests for can-id-map."""

import textwrap

import pytest

from can_id_map import SpecError, emit_all, parse_spec
from can_id_map.cli import main
from can_id_map.emit import emit_dispatch_source, emit_ids_header, emit_protocol_doc

SPEC = textwrap.dedent("""
    bus:
      name: Powertrain
      prefix: PT
      id_format: standard
    messages:
      - name: motor_command
        id: 0x100
        dlc: 8
        sender: vcu
        period_ms: 10
        description: Commanded torque.
        signals:
          - name: torque
            start_bit: 0
            length: 16
            type: signed
            scale: 0.1
            unit: Nm
          - name: enable
            start_bit: 16
            length: 1
            type: bool
      - name: emergency_stop
        id: 0x010
        dlc: 1
""").strip()


def _spec(text=SPEC):
    return parse_spec(text)


def _bad(text, message):
    with pytest.raises(SpecError, match=message):
        parse_spec(textwrap.dedent(text).strip())


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------

def test_messages_sort_by_identifier():
    """Arbitration order, not file order - the doc reads like the bus behaves."""
    assert [m.name for m in _spec().messages] == ["emergency_stop", "motor_command"]


def test_hex_and_decimal_ids_are_both_accepted():
    spec = _spec(SPEC.replace("id: 0x100", "id: 256"))
    assert any(m.id == 0x100 for m in spec.messages)


def test_signal_attributes_survive_parsing():
    torque = next(s for m in _spec().messages if m.name == "motor_command"
                  for s in m.signals if s.name == "torque")
    assert (torque.length, torque.scale, torque.unit, torque.is_signed) == \
           (16, 0.1, "Nm", True)


@pytest.mark.parametrize("length,expected", [
    (1, "uint8_t"), (8, "uint8_t"), (9, "uint16_t"),
    (16, "uint16_t"), (17, "uint32_t"), (32, "uint32_t"),
])
def test_signal_c_type_width(length, expected):
    from can_id_map.model import Signal
    assert Signal("s", 0, length).c_type == expected


def test_signed_signal_gets_a_signed_c_type():
    from can_id_map.model import Signal
    assert Signal("s", 0, 16, type="signed").c_type == "int16_t"


# --------------------------------------------------------------------------
# Validation - the reason this is a tool and not a template
# --------------------------------------------------------------------------

def test_duplicate_id_is_rejected():
    _bad("""
        bus: {prefix: PT}
        messages:
          - {name: a, id: 0x100, dlc: 8}
          - {name: b, id: 0x100, dlc: 8}
    """, "duplicate CAN id")


def test_duplicate_name_is_rejected():
    _bad("""
        bus: {prefix: PT}
        messages:
          - {name: a, id: 0x100, dlc: 8}
          - {name: a, id: 0x101, dlc: 8}
    """, "duplicate message name")


def test_standard_id_over_11_bits_is_rejected():
    _bad("""
        bus: {prefix: PT, id_format: standard}
        messages:
          - {name: a, id: 0x800, dlc: 8}
    """, "out of range for a standard")


def test_extended_id_is_allowed_when_declared():
    spec = parse_spec(textwrap.dedent("""
        bus: {prefix: PT, id_format: extended}
        messages:
          - {name: a, id: 0x18FF0102, dlc: 8}
    """).strip())
    assert spec.messages[0].extended is True
    assert spec.messages[0].id_hex == "0x18FF0102"


def test_extended_id_over_29_bits_is_rejected():
    _bad("""
        bus: {prefix: PT, id_format: extended}
        messages:
          - {name: a, id: 0x20000000, dlc: 8}
    """, "out of range for an extended")


def test_classic_can_rejects_dlc_over_8():
    _bad("""
        bus: {prefix: PT}
        messages:
          - {name: a, id: 0x100, dlc: 16}
    """, "not a valid classic CAN length")


def test_fd_allows_64_but_not_9():
    spec = parse_spec(textwrap.dedent("""
        bus: {prefix: PT, fd: true}
        messages:
          - {name: a, id: 0x100, dlc: 64}
    """).strip())
    assert spec.messages[0].dlc == 64

    _bad("""
        bus: {prefix: PT, fd: true}
        messages:
          - {name: a, id: 0x100, dlc: 9}
    """, "not a valid CAN FD length")


def test_signal_past_the_end_of_the_message_is_rejected():
    _bad("""
        bus: {prefix: PT}
        messages:
          - name: a
            id: 0x100
            dlc: 2
            signals:
              - {name: s, start_bit: 8, length: 16}
    """, "but the message is only 2 bytes")


def test_overlapping_signals_are_rejected():
    _bad("""
        bus: {prefix: PT}
        messages:
          - name: a
            id: 0x100
            dlc: 8
            signals:
              - {name: s1, start_bit: 0, length: 16}
              - {name: s2, start_bit: 8, length: 8}
    """, "overlap")


def test_adjacent_signals_are_fine():
    spec = parse_spec(textwrap.dedent("""
        bus: {prefix: PT}
        messages:
          - name: a
            id: 0x100
            dlc: 8
            signals:
              - {name: s1, start_bit: 0, length: 16}
              - {name: s2, start_bit: 16, length: 8}
    """).strip())
    assert len(spec.messages[0].signals) == 2


def test_name_that_is_not_a_c_identifier_is_rejected():
    _bad("""
        bus: {prefix: PT}
        messages:
          - {name: motor-command, id: 0x100, dlc: 8}
    """, "not a valid C identifier")


def test_unknown_signal_type_is_rejected_with_the_valid_list():
    _bad("""
        bus: {prefix: PT}
        messages:
          - name: a
            id: 0x100
            dlc: 8
            signals:
              - {name: s, start_bit: 0, length: 8, type: sint}
    """, "unknown type")


def test_missing_id_is_rejected():
    _bad("""
        bus: {prefix: PT}
        messages:
          - {name: a, dlc: 8}
    """, "missing 'id'")


def test_empty_message_list_is_rejected():
    _bad("bus: {prefix: PT}\nmessages: []", "non-empty list")


def test_invalid_yaml_is_reported_as_such():
    _bad("bus: {prefix: PT\nmessages:", "invalid YAML")


# --------------------------------------------------------------------------
# Generated C
# --------------------------------------------------------------------------

def test_header_defines_ids_and_lengths():
    header = emit_ids_header(_spec())
    assert "#define PT_ID_MOTOR_COMMAND  0x100u" in header.replace("   ", "  ")
    assert "PT_DLC_MOTOR_COMMAND" in header
    assert "PT_MSG_COUNT = 2" in header


def test_header_has_include_guards_and_extern_c():
    header = emit_ids_header(_spec())
    assert header.count("#ifndef PT_CAN_IDS_H") == 1
    assert 'extern "C" {' in header


def test_dispatch_rejects_a_wrong_length_frame():
    """A truncated frame must never reach a handler that reads past its end."""
    source = emit_dispatch_source(_spec())
    assert "if (len != PT_DLC_MOTOR_COMMAND)" in source
    assert "PT_OnBadLength(id, PT_DLC_MOTOR_COMMAND, len);" in source


def test_dispatch_has_a_case_per_message_and_a_default():
    source = emit_dispatch_source(_spec())
    assert source.count("    case PT_ID_") == 2
    assert "PT_OnUnknown(id, data, len);" in source


def test_handlers_are_weak_so_users_override_only_what_they_need():
    source = emit_dispatch_source(_spec())
    assert "__attribute__((weak)) void PT_On_motor_command" in source
    assert "__attribute__((weak)) void PT_On_emergency_stop" in source


def test_message_table_is_emitted_in_id_order():
    source = emit_dispatch_source(_spec())
    first = source.index("PT_ID_EMERGENCY_STOP")
    second = source.index("PT_ID_MOTOR_COMMAND")
    assert first < second


# --------------------------------------------------------------------------
# Generated documentation
# --------------------------------------------------------------------------

def test_protocol_doc_lists_every_message_and_signal():
    doc = emit_protocol_doc(_spec())
    assert "`0x100`" in doc and "`0x010`" in doc
    assert "`torque`" in doc
    assert "0..15" in doc          # 16-bit signal bit range
    assert "| 16 |" in doc         # single-bit signal shows the bare bit


def test_protocol_doc_marks_itself_generated():
    assert "Generated by can-id-map" in emit_protocol_doc(_spec())


def test_emit_all_produces_the_four_artefacts():
    assert set(emit_all(_spec())) == {
        "pt_can_ids.h", "pt_can_dispatch.h", "pt_can_dispatch.c", "PROTOCOL.md"}


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def _spec_file(tmp_path, text=SPEC):
    path = tmp_path / "can.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_cli_check_ok(tmp_path, capsys):
    assert main(["check", str(_spec_file(tmp_path))]) == 0
    assert "2 message(s), 2 signal(s)" in capsys.readouterr().out


def test_cli_check_reports_the_spec_error(tmp_path, capsys):
    path = _spec_file(tmp_path, "bus: {prefix: PT}\nmessages:\n"
                                "  - {name: a, id: 0x100, dlc: 8}\n"
                                "  - {name: b, id: 0x100, dlc: 8}\n")
    assert main(["check", str(path)]) == 2
    assert "duplicate CAN id" in capsys.readouterr().err


def test_cli_gen_writes_all_four_files(tmp_path):
    out = tmp_path / "gen"
    assert main(["gen", str(_spec_file(tmp_path)), "--out", str(out)]) == 0
    assert {p.name for p in out.iterdir()} == {
        "pt_can_ids.h", "pt_can_dispatch.h", "pt_can_dispatch.c", "PROTOCOL.md"}


def test_cli_verify_detects_a_stale_checkout(tmp_path, capsys):
    spec = _spec_file(tmp_path)
    out = tmp_path / "gen"
    main(["gen", str(spec), "--out", str(out)])
    assert main(["gen", str(spec), "--out", str(out), "--verify"]) == 0

    spec.write_text(SPEC.replace("id: 0x100", "id: 0x123"), encoding="utf-8")
    assert main(["gen", str(spec), "--out", str(out), "--verify"]) == 1
    assert "out of date" in capsys.readouterr().err


def test_cli_missing_file(tmp_path, capsys):
    assert main(["check", str(tmp_path / "nope.yaml")]) == 2
    assert "no such file" in capsys.readouterr().err
