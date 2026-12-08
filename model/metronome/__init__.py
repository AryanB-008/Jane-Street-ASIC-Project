"""Metronome golden model: decoder, cycle-accurate ISS, encoders."""
from .decode import decode, Insn  # noqa: F401
from .iss import Machine, Retire  # noqa: F401
from . import iss  # noqa: F401
