"""Terminal styling, status icons and encoding-safe output helpers."""
from __future__ import annotations

import os
import re
import sys

RESET = "\x1b[0m"
BOLD = "\x1b[1m"
DIM = "\x1b[2m"
RED = "\x1b[31m"
GREEN = "\x1b[32m"
YELLOW = "\x1b[33m"
CYAN = "\x1b[36m"
MAGENTA = "\x1b[35m"
HIGHLIGHT = "\x1b[1;33m"

_ICON_PROBE = "✔⚠✖…·─"

_ANSI_RE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"               # CSI sequences (colors, cursor moves)
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?"    # OSC sequences (titles, hyperlinks)
    r"|\x1b[@-Z\\-_]"                         # other 2-byte ESC sequences
)
_CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def sanitize(text) -> str:
    """Strip terminal escape sequences and control characters from untrusted text.

    Newlines and tabs are preserved; everything else in C0/C1/DEL is dropped so
    source logs can never inject raw ESC bytes into human-readable CLI output.
    """
    cleaned = _ANSI_RE.sub("", str(text))
    return _CTRL_RE.sub("", cleaned)


def _target_encoding(stream) -> str:
    """Encoding used for human output: PYTHONIOENCODING when set, else UTF-8."""
    explicit = os.environ.get("PYTHONIOENCODING", "").split(":")[0].strip()
    if explicit:
        try:
            "".encode(explicit)
            return explicit
        except LookupError:
            pass
    return "utf-8"


def _can_encode(stream, text: str) -> bool:
    try:
        text.encode(_target_encoding(stream))
        return True
    except UnicodeEncodeError:
        return False


def emit(stream, text: str) -> None:
    """Write text using the target encoding, degrading safely instead of emitting '?'."""
    enc = _target_encoding(stream)
    data = text.encode(enc, errors="backslashreplace")
    buf = getattr(stream, "buffer", None)
    if buf is not None:
        try:
            stream.flush()
        except (AttributeError, ValueError):
            pass
        buf.write(data)
        buf.flush()
    else:
        stream.write(data.decode(enc, errors="replace"))


class Theme:
    """Resolves color + icon capabilities for a CLI invocation."""

    def __init__(self, color: str = "auto", stream=None, err_stream=None) -> None:
        self.stream = stream or sys.stdout
        self.err_stream = err_stream or sys.stderr
        mode = color or "auto"
        if mode == "always":
            self.color = True
        elif mode == "never":
            self.color = False
        else:
            is_tty = bool(getattr(self.stream, "isatty", lambda: False)())
            self.color = is_tty and "NO_COLOR" not in os.environ

    # -- capability markers ------------------------------------------------
    def ok(self) -> str:
        return "✔" if self.color and _can_encode(self.stream, "✔") else "[ok]"

    def warn(self) -> str:
        return "⚠" if self.color and _can_encode(self.stream, "⚠") else "[warn]"

    def error(self) -> str:
        if self.color and _can_encode(self.err_stream, "✖"):
            return self.paint("✖", RED, stream=self.err_stream)
        return "[error]"

    # -- styling -----------------------------------------------------------
    def paint(self, text: str, code: str, stream=None) -> str:
        if not self.color:
            return text
        return f"{code}{text}{RESET}"

    def bold(self, text: str) -> str:
        return self.paint(text, BOLD)

    def dim(self, text: str) -> str:
        return self.paint(text, DIM)

    def red(self, text: str) -> str:
        return self.paint(text, RED)

    def green(self, text: str) -> str:
        return self.paint(text, GREEN)

    def yellow(self, text: str) -> str:
        return self.paint(text, YELLOW)

    def cyan(self, text: str) -> str:
        return self.paint(text, CYAN)

    def magenta(self, text: str) -> str:
        return self.paint(text, MAGENTA)

    def highlight(self, text: str) -> str:
        return self.paint(text, HIGHLIGHT)
