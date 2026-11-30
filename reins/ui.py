"""The chat box. Swap this class out to give Reins a different UI.

The app only ever calls Box().draw(title, transcript, status, frame).
`transcript` is a list of (speaker, text, ansi_color) tuples, oldest first.
"""
import os
import shutil
import sys
import textwrap

NOTE_SPEAKERS = ("·", "⚙")   # system notes and tool lines: no blank line after them


class Box:
    """Full-screen framed chat window, redrawn in place with ANSI codes."""

    def __init__(self):
        if os.name == "nt":
            os.system("")             # switches on ANSI colors in the Windows console

    def draw(self, title, transcript, status="", frame="0"):
        cols, rows = shutil.get_terminal_size((80, 24))
        inner = max(cols - 4, 20)     # "│ " + text + " │"
        height = max(rows - 4, 3)     # top border, bottom border, input line, spare

        lines = []
        for who, text, color in transcript:
            prefix = f"{who}: "
            pad = " " * len(prefix)
            for i, para in enumerate(text.split("\n") or [""]):
                wrapped = textwrap.wrap(para, inner, initial_indent=prefix if i == 0 else pad,
                                        subsequent_indent=pad, drop_whitespace=False) or [""]
                lines += [(w, color) for w in wrapped]
            if who not in NOTE_SPEAKERS:
                lines.append(("", ""))
        body = lines[-height:]                         # newest lines stay visible
        body = [("", "")] * (height - len(body)) + body

        f = lambda s: f"\x1b[{frame}m{s}\x1b[0m"      # paint the frame in this window's color
        head = f" {title} "[: cols - 3]
        out = ["\x1b[H" + f(f"┌─{head}{'─' * (cols - 3 - len(head))}┐") + "\x1b[K"]
        for text, color in body:
            cell = text[:inner].ljust(inner)
            cell = f"\x1b[{color}m{cell}\x1b[0m" if color else cell
            out.append(f("│ ") + cell + f(" │") + "\x1b[K")
        foot = f" {status} "[: cols - 2] if status else ""
        out.append(f(f"└{'─' * (cols - 2 - len(foot))}{foot}┘") + "\x1b[K\n\x1b[J")
        sys.stdout.write("\n".join(out))
        sys.stdout.flush()
