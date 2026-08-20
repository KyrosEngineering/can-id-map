# can-id-map

One YAML message map. The ID header, the RX dispatch table and the protocol document
all come out of it, so they cannot disagree.

```
$ can-id-map gen powertrain.yaml --out gen/
wrote gen/pt_can_ids.h
wrote gen/pt_can_dispatch.h
wrote gen/pt_can_dispatch.c
wrote gen/PROTOCOL.md
```

## Why this exists

Every CAN project has three descriptions of the same bus: a spreadsheet somebody
emailed around, a header full of `#define`s, and a `switch` statement in the RX
callback. They agree on the day they're written and never again.

The failure is dull and expensive. Someone adds a message to the spreadsheet and not
the header. Someone changes a DLC and the receiver reads two bytes past the end of a
frame. Someone writes `0x101` where they meant `0x110` and the bug presents as a
sensor that "sometimes reads zero."

Generate all three from one file and the class of bug disappears.

## Install

```
pip install can-id-map
```

## The spec

```yaml
bus:
  name: Powertrain
  prefix: PT              # C prefix: PT_ID_*, PT_Dispatch, PT_On_*
  id_format: standard     # standard (11-bit) or extended (29-bit)
  fd: false               # true allows CAN FD lengths up to 64

messages:
  - name: motor_command
    id: 0x100
    dlc: 8
    sender: vcu
    period_ms: 10
    description: Commanded torque and operating mode.
    signals:
      - name: torque_setpoint
        start_bit: 0
        length: 16
        type: signed
        scale: 0.1
        unit: Nm
      - name: enable
        start_bit: 16
        length: 1
        type: bool
```

A full example is in [examples/powertrain.yaml](examples/powertrain.yaml).

## What it refuses to generate

Validation is the point. A spec that would produce broken firmware is rejected with a
message that says which message, which signal, and why:

- Duplicate identifier, or duplicate message name.
- An identifier that doesn't fit its format — `0x800` in an 11-bit map, `0x20000000`
  in a 29-bit one.
- A DLC that isn't a legal length. Classic CAN is 0–8; CAN FD is 0–8, 12, 16, 20, 24,
  32, 48, 64. `dlc: 9` is not a thing and the tool says so.
- A signal that runs off the end of its message.
- Two signals that overlap. Adjacent is fine; overlapping is a bug you'd otherwise
  find with a scope.
- A name that isn't a valid C identifier, before it becomes a compiler error.

## What it generates

**`pt_can_ids.h`** — `PT_ID_*` and `PT_DLC_*` constants, an enum over every message, and
a metadata table you can iterate for logging or a bus monitor.

**`pt_can_dispatch.h` / `.c`** — the router:

```c
int PT_Dispatch(uint32_t id, const uint8_t *data, size_t len);
```

Call it from your RX callback. It looks the identifier up in a `switch`, **checks the
length against the map**, and calls the handler for that message. A frame with the
wrong DLC goes to `PT_OnBadLength()` instead of a handler — so a truncated frame can't
lead to a read past its end, which is the whole reason to have a generated dispatcher
rather than a hand-written one.

Every handler is emitted `__attribute__((weak))` as a no-op. Override the ones you
care about:

```c
void PT_On_motor_command(const uint8_t *data, size_t len)
{
    int16_t torque_raw = (int16_t)(data[0] | (data[1] << 8));
    /* ... */
}
```

Messages you never implement are silently ignored, which means adding a message to the
spec never breaks a build.

**`PROTOCOL.md`** — the same facts as a table, for the people who won't read a header.
Messages are ordered by identifier, so the document reads in arbitration priority
order.

## Keep it honest in CI

```
can-id-map gen can.yaml --out gen/ --verify
```

Exits `1` if any generated file differs from what the spec would produce right now. Add
it to CI and a hand-edited header stops being possible.

```yaml
- name: Generated CAN code matches the spec
  run: |
    pip install can-id-map
    can-id-map gen bus/can.yaml --out firmware/gen --verify
```

## As a library

```python
from can_id_map import emit_all, load_spec

spec = load_spec("can.yaml")
for name, content in emit_all(spec).items():
    print(name, len(content))
```

## Limitations, stated plainly

- **Little-endian, byte-aligned thinking.** Signals are described as a bit offset and a
  length. The generator does not emit pack/unpack code, so bit ordering is yours to
  implement — deliberately, because Intel vs Motorola byte order is a decision that
  should be explicit in your codebase rather than silently baked into generated code.
- **Not a DBC replacement.** No multiplexed signals, no value tables, no node
  topology, no bus timing. If you need those, use a DBC and a DBC toolchain. This is
  for projects where the DBC would be overkill and the spreadsheet is what you actually
  have.
- **GCC/Clang.** The weak handlers use `__attribute__((weak))`. On IAR or Keil you'll
  want `__weak` instead — one line in the generator.
- **Linear search in `PT_Lookup()`.** Fine for tens of messages; if you have hundreds
  and a tight RX budget, the `switch` in `PT_Dispatch` is the fast path and the lookup
  is for tooling.

## Testing

```
python -m pytest
```

39 tests: every validation rule, the generated C's structure, and the CLI. The example
spec's generated dispatcher is also cross-compiled with
`arm-none-eabi-gcc -Wall -Wextra -Werror` for Cortex-M4 as part of development, so the
output is known to build clean, not just to look right.

## License

MIT — see [LICENSE](LICENSE).

Built by [Kyros Engineering](https://kyrosengineering.com). We do embedded firmware,
CAN/FDCAN bring-up, and the boring generators that stop three documents from drifting
apart.
