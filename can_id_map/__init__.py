"""One YAML message map, three artefacts that cannot disagree."""

from .emit import (  # noqa: F401
    emit_all,
    emit_dispatch_header,
    emit_dispatch_source,
    emit_ids_header,
    emit_protocol_doc,
)
from .model import Message, Signal, Spec, SpecError, load_spec, parse_spec  # noqa: F401

__version__ = "1.0.0"
__all__ = [
    "emit_all", "emit_dispatch_header", "emit_dispatch_source", "emit_ids_header",
    "emit_protocol_doc", "Message", "Signal", "Spec", "SpecError", "load_spec",
    "parse_spec", "__version__",
]
