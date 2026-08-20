"""Command-line entry point: `can-id-map`.

    can-id-map check can.yaml            # validate only
    can-id-map gen can.yaml --out gen/   # write header, dispatch table, protocol doc
    can-id-map gen can.yaml --out gen/ --verify   # CI: fail if generated files are stale
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .emit import emit_all
from .model import SpecError, load_spec

EXIT_OK = 0
EXIT_STALE = 1
EXIT_USAGE = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="can-id-map",
        description="Generate CAN ID headers, an RX dispatch table and a protocol "
                    "document from one YAML message map.")
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="validate the spec and print a summary")
    check.add_argument("spec", type=Path)

    gen = sub.add_parser("gen", help="generate the artefacts")
    gen.add_argument("spec", type=Path)
    gen.add_argument("--out", type=Path, required=True, help="output directory")
    gen.add_argument("--verify", action="store_true",
                     help="do not write; exit 1 if any output would change")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)

    if not args.spec.exists():
        sys.stderr.write(f"can-id-map: no such file: {args.spec}\n")
        return EXIT_USAGE

    try:
        spec = load_spec(args.spec)
    except SpecError as exc:
        sys.stderr.write(f"can-id-map: {args.spec}: {exc}\n")
        return EXIT_USAGE

    if args.command == "check":
        signals = sum(len(m.signals) for m in spec.messages)
        sys.stdout.write(
            f"OK - {len(spec.messages)} message(s), {signals} signal(s), "
            f"{'CAN FD' if spec.fd else 'classic CAN'}, prefix {spec.prefix}.\n")
        return EXIT_OK

    artefacts = emit_all(spec, source=args.spec.name)

    if args.verify:
        stale = []
        for name, content in artefacts.items():
            target = args.out / name
            if not target.exists() or target.read_text(encoding="utf-8") != content:
                stale.append(name)
        if stale:
            sys.stderr.write(
                "can-id-map: generated files are out of date with the spec:\n" +
                "".join(f"  {name}\n" for name in stale) +
                f"Run: can-id-map gen {args.spec} --out {args.out}\n")
            return EXIT_STALE
        sys.stdout.write(f"OK - {len(artefacts)} generated file(s) match the spec.\n")
        return EXIT_OK

    args.out.mkdir(parents=True, exist_ok=True)
    for name, content in artefacts.items():
        (args.out / name).write_text(content, encoding="utf-8")
        sys.stdout.write(f"wrote {args.out / name}\n")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
