#!/usr/bin/env python3
"""Minimal dark-screen terminal reader (Variant 1: Soft Focus).

Hardened for Termux, SSH, and tmux:
- Uses the alternate screen buffer so normal shell history stays clean.
- Disables terminal auto-wrap while drawing and never emits ESC[3J.
- Uses row-level diffing to avoid screen flicker over SSH.
- Measures real Unicode display width (handles emojis and wide characters).
- Uses an open-right prompt line so typing/pasting never overwrites a border.
- Handles SIGWINCH and live size polling cleanly.
- Standard Python library only (no extra packages required).
"""

import os
import re
import select
import shutil
import signal
import sys
import threading
import time
import unicodedata

# ANSI escape codes (24-bit truecolor on a pure black background)
RESET = "\033[0m"
HIDE_CURSOR = "\033[?25l"
SHOW_CURSOR = "\033[?25h"
ALT_SCREEN_ON = "\033[?1049h"
ALT_SCREEN_OFF = "\033[?1049l"
AUTOWRAP_OFF = "\033[?7l"
AUTOWRAP_ON = "\033[?7h"
CLEAR_SCREEN = "\033[2J\033[H"
CURSOR_HOME = "\033[H"
ERASE_EOL = "\033[K"
BG_BLACK = "\033[48;2;0;0;0m"
SET_TERM_BLACK = "\033]11;#000000\007"
RESET_TERM_BG = "\033]111\007"
BOLD = "\033[1m"
DIM = "\033[2m"

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
DEFAULT_FINISH_KEYS = "r  replay     n  new text     q  quit"


def _fg(r: int, g: int, b: int) -> str:
    return f"\033[38;2;{r};{g};{b}m"


def _char_width(ch: str) -> int:
    """Return the visible terminal column width of one Unicode character."""
    if unicodedata.combining(ch):
        return 0
    code = ord(ch)
    if code < 32 or code == 127:
        return 0
    # Common emoji and pictograph blocks occupy 2 columns in most terminals
    if (
        0x1F300 <= code <= 0x1FAFF
        or 0x2600 <= code <= 0x27BF
        or 0x2B00 <= code <= 0x2BFF
    ):
        return 2
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def _display_width(text: str) -> int:
    """Return the visible column width of plain text (without ANSI codes)."""
    return sum(_char_width(ch) for ch in text)


def _truncate_width(text: str, max_width: int, suffix: str = "") -> str:
    """Trim plain text to fit within max_width visible terminal columns."""
    if max_width <= 0:
        return ""
    if _display_width(text) <= max_width:
        return text
    suffix_w = _display_width(suffix)
    limit = max(0, max_width - suffix_w)
    used = 0
    out: list[str] = []
    for ch in text:
        w = _char_width(ch)
        if used + w > limit:
            break
        out.append(ch)
        used += w
    return "".join(out).rstrip() + suffix


def _wrap(text: str, width: int) -> list[str]:
    """Wrap text into lines that fit safely within width visible columns."""
    safe_width = max(8, width)
    wrapped: list[str] = []
    for paragraph in text.splitlines() or [""]:
        paragraph = paragraph.strip()
        if not paragraph:
            wrapped.append("")
            continue
        words = paragraph.split(" ")
        current = ""
        current_w = 0
        for word in words:
            word_w = _display_width(word)
            if word_w > safe_width:
                if current:
                    wrapped.append(current)
                    current = ""
                    current_w = 0
                piece = ""
                piece_w = 0
                for ch in word:
                    cw = _char_width(ch)
                    if piece_w + cw > safe_width and piece:
                        wrapped.append(piece)
                        piece = ch
                        piece_w = cw
                    else:
                        piece += ch
                        piece_w += cw
                current = piece
                current_w = piece_w
            elif not current:
                current = word
                current_w = word_w
            elif current_w + 1 + word_w <= safe_width:
                current += " " + word
                current_w += 1 + word_w
            else:
                wrapped.append(current)
                current = word
                current_w = word_w
        if current:
            wrapped.append(current)
    return wrapped or [""]


def _layout_metrics() -> tuple[int, int, int, int]:
    """Return (cols, rows, left_margin, content_width) for the current terminal."""
    cols, rows = shutil.get_terminal_size((72, 24))
    cols = max(24, cols)
    rows = max(10, rows)

    # Keep content strictly narrower than cols so lines never hit the auto-wrap edge
    if cols < 40:
        content_width = max(20, cols - 2)
        left_margin = max(0, (cols - content_width) // 2)
    elif cols < 78:
        content_width = cols - 4
        left_margin = 2
    else:
        content_width = 74
        left_margin = max(2, (cols - content_width) // 2)

    return cols, rows, left_margin, content_width


def _paint_row(line: str, cols: int) -> str:
    """Paint the full row pure black (uses spaces too, for terminals without BCE)."""
    visible = _display_width(_ANSI_RE.sub("", line))
    fill = " " * max(0, cols - visible)
    return f"{BG_BLACK}{line}{RESET}{BG_BLACK}{fill}{ERASE_EOL}"


def _clean_for_match(text: str) -> str:
    """Simplify text so display paragraphs can match voice text_pieces reliably."""
    text = re.sub(r"[*#`]", "", text)
    text = re.sub(r"\s+", " ", text).strip().lower()
    return text


def build_blocks(display_text: str, text_pieces: list[str]) -> list[dict]:
    """Build heading and piece blocks from formatted display text and real text_pieces.

    Keeps markdown headings (#, ##, ###) intact for the screen while keeping
    every piece index aligned with the text_pieces list generated by main.py.
    """
    headings: list[tuple[int, int, str]] = []
    body_parts: list[str] = []
    body_len = 0

    for raw_line in display_text.replace("\r\n", "\n").replace("\r", "\n").splitlines():
        match = re.match(r"^\s*(#{1,3})\s+(.+?)\s*$", raw_line)
        if match:
            level = len(match.group(1))
            title = re.sub(r"[*`]", "", match.group(2)).strip()
            if title:
                headings.append((body_len, level, title))
        else:
            cleaned = _clean_for_match(raw_line)
            if cleaned:
                body_parts.append(cleaned)
                body_len += len(cleaned) + 1

    if not headings:
        return [{"type": "piece", "index": i, "text": p} for i, p in enumerate(text_pieces)]

    full_body = " ".join(body_parts)
    blocks: list[dict] = []
    next_heading = 0
    cursor = 0

    for index, piece in enumerate(text_pieces):
        probe = _clean_for_match(piece)[:40]
        piece_pos = full_body.find(probe, cursor) if probe else cursor
        if piece_pos == -1:
            piece_pos = cursor

        while next_heading < len(headings) and headings[next_heading][0] <= piece_pos:
            _, level, title = headings[next_heading]
            blocks.append({"type": "heading", "level": level, "text": title})
            next_heading += 1

        blocks.append({"type": "piece", "index": index, "text": piece})
        cursor = max(cursor, piece_pos + len(probe))

    while next_heading < len(headings):
        _, level, title = headings[next_heading]
        blocks.append({"type": "heading", "level": level, "text": title})
        next_heading += 1

    return blocks


def prompt_input(message: str = "Paste text, a file path, or a web link") -> str:
    """Show a clean pure-black input screen and return the user's input string.

    Uses an open-right prompt line (no right border wall) so long text or web
    links can wrap naturally without breaking box borders.
    """
    os.system("")
    cols, rows, left_margin, content_width = _layout_metrics()
    pad = " " * left_margin
    rule_w = min(content_width, cols - 2)
    border = _fg(95, 102, 112)
    top_blank = max(1, (rows - 7) // 3)

    lines = [""] * top_blank
    lines.append(f"{pad}{_fg(180, 186, 194)}{_truncate_width(message, content_width)}{RESET}")
    lines.append("")
    lines.append(f"{pad}{border}{'─' * rule_w}{RESET}")
    lines.append(f"{pad}{_fg(245, 205, 120)}▸{RESET} ")
    lines.append(f"{pad}{border}{'─' * rule_w}{RESET}")
    lines.append("")
    lines.append(f"{pad}{DIM}{_fg(95, 100, 108)}Enter to start{RESET}")
    while len(lines) < rows:
        lines.append("")
    lines = lines[:rows]

    rendered = "\n".join(_paint_row(line, cols) for line in lines)
    sys.stdout.write(f"{ALT_SCREEN_ON}{AUTOWRAP_OFF}{SET_TERM_BLACK}{BG_BLACK}{CLEAR_SCREEN}{rendered}")

    # Place cursor right after "▸ " on the open input line
    prompt_row = top_blank + 4
    prompt_col = left_margin + 3
    sys.stdout.write(f"\033[{prompt_row};{prompt_col}H{BG_BLACK}{_fg(248, 248, 245)}{SHOW_CURSOR}")
    sys.stdout.flush()

    try:
        first_line = input()
        lines_collected = [first_line]

        # Capture any remaining lines from a multi-line paste so nothing spills onto the terminal
        if sys.stdin.isatty():
            fd = sys.stdin.fileno()
            extra_chunks: list[bytes] = []
            while True:
                ready, _, _ = select.select([fd], [], [], 0.15)
                if not ready:
                    break
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                extra_chunks.append(chunk)
            if extra_chunks:
                extra_text = b"".join(extra_chunks).decode("utf-8", errors="ignore")
                extra_text = extra_text.replace("\r\n", "\n").replace("\r", "\n")
                lines_collected.append(extra_text)

        user_value = "\n".join(lines_collected)
        user_value = user_value.replace("\x1b[200~", "").replace("\x1b[201~", "")
    except (EOFError, KeyboardInterrupt):
        user_value = ""
    finally:
        sys.stdout.write(f"{RESET}{AUTOWRAP_ON}{SHOW_CURSOR}{RESET_TERM_BG}{ALT_SCREEN_OFF}")
        sys.stdout.flush()

    return user_value.strip()


def read_key() -> str:
    """Read one single key press (lowercase) without cluttering the screen."""
    if not sys.stdin.isatty():
        try:
            line = input().strip().lower()
            return line[:1] if line else "q"
        except (EOFError, KeyboardInterrupt):
            return "q"

    import termios
    import tty

    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
        if ch == "\x03":  # Ctrl+C
            return "q"
        return ch.lower()
    except (EOFError, KeyboardInterrupt):
        return "q"
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)


class ReaderUI:
    """Live auto-sizing dark-screen reader for text pieces and playback state."""

    def __init__(self, blocks: list[dict] | None = None, auto_spinner: bool = True):
        self.blocks: list[dict] = list(blocks) if blocks else []
        self.states: dict[int, str] = {}
        self.speaking_text: str | None = None
        self.bottom_tone: str = "speak"  # "speak" | "error" | "keys"
        self.activity: str = ""
        self.activity_is_retry: bool = False
        self.header_note: str = ""

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._dirty_event = threading.Event()
        self._spinner_thread: threading.Thread | None = None
        self._spinner_index = 0
        self._auto_spinner = auto_spinner
        self._last_size: tuple[int, int] = (0, 0)
        self._last_frame: list[str] = []
        self._prev_sigwinch = None
        self._entered = False

        for block in self.blocks:
            if block["type"] == "piece":
                self.states[block["index"]] = "wait"

    def __enter__(self) -> "ReaderUI":
        os.system("")
        self._entered = True
        self._last_size = (0, 0)
        self._last_frame = []
        if threading.current_thread() is threading.main_thread() and hasattr(signal, "SIGWINCH"):
            self._prev_sigwinch = signal.getsignal(signal.SIGWINCH)
            signal.signal(signal.SIGWINCH, self._handle_resize)

        sys.stdout.write(
            f"{ALT_SCREEN_ON}{AUTOWRAP_OFF}{SET_TERM_BLACK}{HIDE_CURSOR}{BG_BLACK}{CLEAR_SCREEN}"
        )
        sys.stdout.flush()
        self.render()
        if self._auto_spinner:
            self.start_spinner()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _handle_resize(self, signum, frame) -> None:
        self._dirty_event.set()

    def start_spinner(self) -> None:
        if self._spinner_thread and self._spinner_thread.is_alive():
            return
        self._stop_event.clear()
        self._spinner_thread = threading.Thread(target=self._spinner_loop, daemon=True)
        self._spinner_thread.start()

    def stop_spinner(self) -> None:
        self._stop_event.set()
        self._dirty_event.set()
        if self._spinner_thread and self._spinner_thread.is_alive():
            self._spinner_thread.join(timeout=0.5)
        self._spinner_thread = None

    def close(self) -> None:
        self.stop_spinner()
        if self._prev_sigwinch is not None and threading.current_thread() is threading.main_thread():
            try:
                signal.signal(signal.SIGWINCH, self._prev_sigwinch)
            except (ValueError, OSError):
                pass
            self._prev_sigwinch = None
        if self._entered:
            sys.stdout.write(f"{RESET}{AUTOWRAP_ON}{SHOW_CURSOR}{RESET_TERM_BG}{ALT_SCREEN_OFF}")
            sys.stdout.flush()
            self._entered = False

    def _spinner_loop(self) -> None:
        while not self._stop_event.is_set():
            # Wake right away on resize, or tick every 0.1s for the spinner
            resized_signal = self._dirty_event.wait(0.1)
            self._dirty_event.clear()
            if self._stop_event.is_set():
                break
            try:
                should_render = resized_signal
                with self._lock:
                    size = shutil.get_terminal_size((72, 24))
                    if self.activity:
                        self._spinner_index += 1
                        should_render = True
                    if (size.columns, size.rows) != self._last_size:
                        should_render = True
                if should_render:
                    self.render()
            except Exception:
                # Never let a background UI tick crash the main program
                continue

    def set_loading(self, note: str, activity: str = "loading text") -> None:
        with self._lock:
            self.blocks = []
            self.states = {}
            self.header_note = note
            self.speaking_text = None
            self.bottom_tone = "speak"
            self.activity = activity
            self.activity_is_retry = False
        self.render()

    def set_document(self, blocks: list[dict], activity: str = "processing") -> None:
        with self._lock:
            self.blocks = list(blocks)
            self.states = {
                block["index"]: "wait"
                for block in self.blocks
                if block["type"] == "piece"
            }
            self.header_note = ""
            self.speaking_text = None
            self.bottom_tone = "speak"
            self.activity = activity
            self.activity_is_retry = False
        self.render()

    def set_state(self, piece_index: int, state: str) -> None:
        with self._lock:
            self.states[piece_index] = state
        self.render()

    def set_speaking(self, text: str | None) -> None:
        with self._lock:
            self.speaking_text = text
            self.bottom_tone = "speak"
        self.render()

    def set_activity(self, label: str, is_retry: bool = False) -> None:
        with self._lock:
            self.activity = label
            self.activity_is_retry = is_retry
        self.render()

    def set_error(self, message: str, keys_hint: str = "n  new text     q  quit") -> None:
        with self._lock:
            self.activity = ""
            self.activity_is_retry = False
            self.speaking_text = message
            self.bottom_tone = "error"
            self.header_note = keys_hint
        self.render()

    def set_finished(self, keys_hint: str = DEFAULT_FINISH_KEYS) -> None:
        with self._lock:
            for key in list(self.states.keys()):
                self.states[key] = "done"
            self.activity = ""
            self.activity_is_retry = False
            self.speaking_text = keys_hint
            self.bottom_tone = "keys"
        self.render()

    def _focus_piece_index(self) -> int | None:
        for target_state in ("playing", "retrying", "ready", "wait"):
            for block in self.blocks:
                if block["type"] == "piece" and self.states.get(block["index"]) == target_state:
                    return block["index"]
        for block in reversed(self.blocks):
            if block["type"] == "piece":
                return block["index"]
        return None

    def _render_doc(
        self, left_margin: int, content_width: int
    ) -> tuple[list[str], dict[int, tuple[int, int]]]:
        pad = " " * left_margin
        lines: list[str] = []
        piece_ranges: dict[int, tuple[int, int]] = {}
        pending_heading_start: int | None = None

        if not self.blocks:
            if self.header_note:
                note_color = _fg(120, 126, 134)
                for row in _wrap(self.header_note, content_width):
                    lines.append(f"{pad}{note_color}{row}{RESET}")
            return lines, piece_ranges

        for block in self.blocks:
            if block["type"] == "heading":
                if lines and lines[-1] != "":
                    lines.append("")
                if pending_heading_start is None:
                    pending_heading_start = len(lines)
                level = block.get("level", 1)
                if level == 1:
                    for row in _wrap(block["text"], content_width):
                        lines.append(f"{pad}{BOLD}{_fg(248, 248, 245)}{row}{RESET}")
                    rule_len = min(_display_width(block["text"]), content_width)
                    lines.append(f"{pad}{_fg(68, 72, 80)}{'─' * rule_len}{RESET}")
                else:
                    color = _fg(215, 220, 225) if level == 2 else _fg(188, 196, 206)
                    for row in _wrap(block["text"], content_width):
                        lines.append(f"{pad}{BOLD}{color}{row}{RESET}")
                lines.append("")
                continue

            idx = block["index"]
            st = self.states.get(idx, "wait")
            start_line = pending_heading_start if pending_heading_start is not None else len(lines)
            pending_heading_start = None

            wrapped = _wrap(block["text"], max(12, content_width - 2))
            for i, row in enumerate(wrapped):
                if st == "wait":
                    marker = "  "
                    color = _fg(78, 82, 90)
                elif st == "ready":
                    marker = f"{_fg(110, 205, 145)}●{RESET} " if i == 0 else "  "
                    color = _fg(190, 198, 205)
                elif st == "playing":
                    marker = f"{_fg(245, 205, 120)}│{RESET} "
                    color = f"{BOLD}{_fg(255, 252, 242)}"
                elif st == "retrying":
                    marker = f"{_fg(235, 165, 95)}↻{RESET} " if i == 0 else "  "
                    color = _fg(210, 175, 135)
                else:
                    marker = f"{_fg(90, 130, 105)}·{RESET} " if i == 0 else "  "
                    color = _fg(125, 132, 138)
                lines.append(f"{pad}{marker}{color}{row}{RESET}")

            end_line = len(lines)
            piece_ranges[idx] = (start_line, end_line)
            lines.append("")

        while lines and lines[-1] == "":
            lines.pop()

        return lines, piece_ranges

    def _render_bottom_box(
        self, left_margin: int, content_width: int, cols: int, rows: int
    ) -> list[str]:
        if not self.speaking_text:
            return []

        pad = " " * left_margin
        box_w = min(content_width, cols - 2)
        if self.bottom_tone == "error":
            border = _fg(185, 105, 105)
            lead_char = f"{_fg(225, 125, 125)}!{RESET} "
            text_color = _fg(238, 210, 210)
            max_lines = max(2, min(4, rows - 6))
        elif self.bottom_tone == "keys":
            border = _fg(72, 78, 86)
            lead_char = ""
            text_color = _fg(168, 174, 182)
            max_lines = 2
        else:
            border = _fg(95, 102, 112)
            lead_char = f"{_fg(245, 205, 120)}▸{RESET} "
            text_color = _fg(245, 240, 228)
            max_lines = 2 if rows < 24 else 3

        lead_len = 2 if lead_char else 0
        inner_text_w = max(8, box_w - 4 - lead_len)
        wrapped = _wrap(self.speaking_text, inner_text_w)
        if len(wrapped) > max_lines:
            wrapped = wrapped[:max_lines]
            wrapped[-1] = _truncate_width(wrapped[-1].rstrip(". "), inner_text_w, suffix="...")

        lines = [f"{pad}{border}╭{'─' * (box_w - 2)}╮{RESET}"]
        for i, row in enumerate(wrapped):
            lead = lead_char if i == 0 else ("  " if lead_len else "")
            pad_right = " " * max(0, inner_text_w - _display_width(row))
            lines.append(f"{pad}{border}│{RESET} {lead}{text_color}{row}{pad_right} {border}│{RESET}")
        lines.append(f"{pad}{border}╰{'─' * (box_w - 2)}╯{RESET}")
        return lines

    def _render_activity_line(self, left_margin: int, content_width: int) -> str:
        if not self.activity:
            return ""
        spin = SPINNER_FRAMES[self._spinner_index % len(SPINNER_FRAMES)]
        spin_color = _fg(235, 165, 95) if self.activity_is_retry else _fg(140, 148, 160)
        label = _truncate_width(self.activity, max(4, content_width - 2))
        plain = f"{spin} {label}"
        right_pad = max(0, content_width - _display_width(plain))
        return f"{' ' * left_margin}{' ' * right_pad}{spin_color}{spin}{RESET} {_fg(118, 124, 134)}{label}{RESET}"

    def build_frame(self) -> list[str]:
        """Build the exact screen lines fitted to the current terminal width and height."""
        cols, rows, left_margin, content_width = _layout_metrics()
        top_pad = 1 if rows >= 14 else 0

        footer_lines = self._render_bottom_box(left_margin, content_width, cols, rows)
        if self.bottom_tone == "error" and self.header_note:
            footer_lines.append("")
            hint = _truncate_width(self.header_note, content_width)
            footer_lines.append(f"{' ' * left_margin}{_fg(135, 140, 148)}{hint}{RESET}")
        footer_lines.append(self._render_activity_line(left_margin, content_width))

        gap_above_footer = 1 if (footer_lines and rows >= 12) else 0
        available_doc_rows = max(3, rows - top_pad - gap_above_footer - len(footer_lines))

        if self.bottom_tone == "error" and not self.blocks:
            frame = [""] * max(1, (rows - len(footer_lines)) // 3)
            frame.extend(footer_lines)
            while len(frame) < rows:
                frame.append("")
            return frame[:rows]

        doc_lines, piece_ranges = self._render_doc(left_margin, content_width)
        total_doc = len(doc_lines)

        if total_doc <= available_doc_rows:
            visible_doc = doc_lines
        else:
            focus_idx = self._focus_piece_index()
            if focus_idx is not None and focus_idx in piece_ranges:
                start_line, end_line = piece_ranges[focus_idx]
                desired_top = start_line - max(0, (available_doc_rows - (end_line - start_line)) // 3)
            else:
                desired_top = 0
            scroll_start = max(0, min(desired_top, total_doc - available_doc_rows))
            visible_doc = doc_lines[scroll_start : scroll_start + available_doc_rows]

        frame = [""] * top_pad
        frame.extend(visible_doc)

        blank_fill = max(0, available_doc_rows - len(visible_doc)) + gap_above_footer
        frame.extend([""] * blank_fill)
        frame.extend(footer_lines)
        while len(frame) < rows:
            frame.append("")

        return frame[:rows]

    def render(self) -> None:
        with self._lock:
            cols, rows = shutil.get_terminal_size((72, 24))
            resized = (cols, rows) != self._last_size
            self._last_size = (cols, rows)
            frame = self.build_frame()
            prev_frame = self._last_frame
            self._last_frame = frame

        if resized or len(frame) != len(prev_frame):
            rendered = "\n".join(_paint_row(line, cols) for line in frame)
            sys.stdout.write(f"{BG_BLACK}{CLEAR_SCREEN}{rendered}")
            sys.stdout.flush()
            return

        # Diff update: rewrite only rows that actually changed (prevents SSH/Termux flicker)
        updates: list[str] = []
        for idx, (new_line, old_line) in enumerate(zip(frame, prev_frame), start=1):
            if new_line != old_line:
                updates.append(f"\033[{idx};1H{_paint_row(new_line, cols)}")

        if updates:
            sys.stdout.write("".join(updates))
            sys.stdout.flush()


def _demo() -> None:
    """Quick standalone demo showing auto-sizing and auto-scrolling on a long text."""
    sample_md = """# How Quiet Speech Helps You Think

Speaking slowly gives your mind time to pick simple, clear words. When each sentence has breathing room, listeners understand ideas on the first try without feeling rushed.

## Why Calm Pauses Matter

A short pause after a thought lets the previous idea settle before a new one begins. Polite tone and steady pace turn long text into something easy and pleasant to hear.

## Reading Long Pages Comfortably

When a document is taller than your screen, this view moves softly so the active piece stays easy to follow while the bottom speaking box stays in one calm place.

Good reading sounds natural when headings stand apart from body text, and every finished piece lights up softly while the next piece is prepared quietly in the background.

## Finishing Clearly

Once the final piece is ready, the bottom-right spinner disappears on its own so the screen feels completely still until you choose what to do next.
"""
    pieces = [
        "Speaking slowly gives your mind time to pick simple, clear words. When each sentence has breathing room, listeners understand ideas on the first try without feeling rushed.",
        "A short pause after a thought lets the previous idea settle before a new one begins. Polite tone and steady pace turn long text into something easy and pleasant to hear.",
        "When a document is taller than your screen, this view moves softly so the active piece stays easy to follow while the bottom speaking box stays in one calm place.",
        "Good reading sounds natural when headings stand apart from body text, and every finished piece lights up softly while the next piece is prepared quietly in the background.",
        "Once the final piece is ready, the bottom-right spinner disappears on its own so the screen feels completely still until you choose what to do next.",
    ]
    blocks = build_blocks(sample_md, pieces)

    try:
        user_text = prompt_input()
        if not user_text:
            user_text = "demo"
        with ReaderUI() as ui:
            ui.set_loading(user_text, activity="loading text")
            time.sleep(1.2)
            ui.set_document(blocks, activity="processing")
            time.sleep(1.2)
            for i in range(len(pieces)):
                ui.set_state(i, "ready")
                time.sleep(0.5 if i == 0 else 0.1)
                if i > 0:
                    ui.set_state(i - 1, "done")
                ui.set_state(i, "playing")
                ui.set_speaking(pieces[i])
                if i + 1 < len(pieces):
                    ui.set_activity("processing")
                else:
                    ui.set_activity("")
                time.sleep(1.8)
            ui.set_finished()
            time.sleep(2.2)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    _demo()
