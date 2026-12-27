#!/usr/bin/env python3
"""Live preview of 4 minimal dark-screen reader layouts for Speak Like Me.

No extra packages are required (standard Python library only).
"""

import argparse
import os
import shutil
import sys
import textwrap
import time

# ANSI helpers (24-bit truecolor with pure black background)
RESET = "\033[0m"
HIDE_CURSOR = "\033[?25l"
SHOW_CURSOR = "\033[?25h"
CLEAR_SCREEN = "\033[2J\033[H"
BG_BLACK = "\033[48;2;0;0;0m"
BOLD = "\033[1m"
DIM = "\033[2m"

def fg(r: int, g: int, b: int) -> str:
    return f"\033[38;2;{r};{g};{b}m"

def bg(r: int, g: int, b: int) -> str:
    return f"\033[48;2;{r};{g};{b}m"


# Sample formatted document matching real headings + paragraph pieces
SAMPLE_DOC = [
    {"type": "heading", "level": 1, "text": "How Quiet Speech Helps You Think"},
    {
        "type": "piece",
        "index": 0,
        "text": (
            "Speaking slowly gives your mind time to pick simple, clear words. "
            "When each sentence has breathing room, listeners understand ideas "
            "on the first try without feeling rushed."
        ),
    },
    {"type": "heading", "level": 2, "text": "Why Calm Pauses Matter"},
    {
        "type": "piece",
        "index": 1,
        "text": (
            "A short pause after a thought lets the previous idea settle before "
            "a new one begins. Polite tone and steady pace turn long text into "
            "something easy and pleasant to hear."
        ),
    },
    {
        "type": "piece",
        "index": 2,
        "text": (
            "Good reading sounds natural when headings stand apart from body "
            "text, and every finished piece lights up softly while the next "
            "piece is prepared quietly in the background."
        ),
    },
]

# Piece states: "wait" | "ready" | "playing" | "done"
TIMELINE = [
    # (seconds, states dict, speaking_snippet, progress 0..1)
    (1.3, {0: "wait", 1: "wait", 2: "wait"}, None, 0.0),
    (1.1, {0: "ready", 1: "wait", 2: "wait"}, None, 0.0),
    (1.4, {0: "playing", 1: "wait", 2: "wait"}, "Speaking slowly gives your mind time to pick simple, clear words.", 0.35),
    (1.5, {0: "playing", 1: "ready", 2: "wait"}, "When each sentence has breathing room, listeners understand ideas...", 0.80),
    (1.4, {0: "done", 1: "playing", 2: "wait"}, "A short pause after a thought lets the previous idea settle.", 0.30),
    (1.5, {0: "done", 1: "playing", 2: "ready"}, "Polite tone and steady pace turn long text into something easy...", 0.78),
    (1.5, {0: "done", 1: "done", 2: "playing"}, "Good reading sounds natural when headings stand apart from body...", 0.45),
    (1.5, {0: "done", 1: "done", 2: "playing"}, "...while the next piece is prepared quietly in the background.", 0.92),
    (1.2, {0: "done", 1: "done", 2: "done"}, None, 1.0),
]


def get_width() -> int:
    cols = shutil.get_terminal_size((72, 24)).columns
    return max(42, min(cols - 4, 74))


def paint_line(text: str, total_cols: int, line_bg: str = BG_BLACK) -> str:
    """Fill the entire row with pure black background."""
    return f"{line_bg}{text}{RESET}{BG_BLACK}\033[K"


def wrap_text(text: str, width: int) -> list[str]:
    return textwrap.wrap(text, width=width) or [""]


def active_heading_for(piece_index: int | None) -> str:
    if piece_index is None:
        return ""
    last_heading = ""
    for block in SAMPLE_DOC:
        if block["type"] == "heading":
            last_heading = block["text"]
        elif block["index"] == piece_index:
            return last_heading
    return last_heading


def current_piece_index(states: dict[int, str]) -> int | None:
    for idx, st in states.items():
        if st == "playing":
            return idx
    return None


def render_variant_1(states, snippet, progress, width, cols) -> list[str]:
    """Variant 1: Soft Focus — calm left bar, green ready dot, rounded bottom box."""
    lines = ["", ""]
    pad = "  "
    inner = width - 4

    for block in SAMPLE_DOC:
        if block["type"] == "heading":
            if block["level"] == 1:
                lines.append(f"{pad}{BOLD}{fg(248, 248, 245)}{block['text']}{RESET}")
                lines.append(f"{pad}{fg(68, 72, 80)}{'─' * min(len(block['text']), inner)}{RESET}")
                lines.append("")
            else:
                lines.append("")
                lines.append(f"{pad}{BOLD}{fg(215, 220, 225)}{block['text']}{RESET}")
                lines.append("")
            continue

        st = states[block["index"]]
        wrapped = wrap_text(block["text"], inner - 2)
        for i, row in enumerate(wrapped):
            if st == "wait":
                marker = "  "
                color = fg(78, 82, 90)
            elif st == "ready":
                marker = f"{fg(110, 205, 145)}●{RESET} " if i == 0 else "  "
                color = fg(190, 198, 205)
            elif st == "playing":
                marker = f"{fg(245, 205, 120)}│{RESET} "
                color = f"{BOLD}{fg(255, 252, 242)}"
            else:
                marker = f"{fg(90, 130, 105)}·{RESET} " if i == 0 else "  "
                color = fg(125, 132, 138)
            lines.append(f"{pad}{marker}{color}{row}{RESET}")
        lines.append("")

    if snippet:
        box_w = min(width, inner + 2)
        border = fg(95, 102, 112)
        lines.append(f"{pad}{border}╭{'─' * (box_w - 2)}╮{RESET}")
        for i, row in enumerate(wrap_text(snippet, box_w - 6)):
            lead = f"{fg(245, 205, 120)}▸{RESET} " if i == 0 else "  "
            pad_right = " " * max(0, box_w - 6 - len(row))
            lines.append(f"{pad}{border}│{RESET} {lead}{fg(245, 240, 228)}{row}{pad_right} {border}│{RESET}")
        lines.append(f"{pad}{border}╰{'─' * (box_w - 2)}╯{RESET}")
    else:
        lines.append("")
        lines.append("")
        lines.append("")

    return lines


def render_variant_2(states, snippet, progress, width, cols) -> list[str]:
    """Variant 2: Highlight Bar — full soft slate band on speaking piece, quiet progress line."""
    lines = ["", ""]
    pad = "  "
    inner = width - 4

    for block in SAMPLE_DOC:
        if block["type"] == "heading":
            if block["level"] == 1:
                lines.append(f"{pad}{BOLD}{fg(255, 255, 255)}{block['text'].upper()}{RESET}")
                lines.append("")
            else:
                lines.append(f"{pad}{BOLD}{fg(180, 198, 220)}{block['text']}{RESET}")
                lines.append("")
            continue

        st = states[block["index"]]
        wrapped = wrap_text(block["text"], inner - 2)
        for row in wrapped:
            fill = " " * max(0, inner - 2 - len(row))
            if st == "wait":
                lines.append(f"{pad}  {fg(72, 76, 84)}{row}{RESET}")
            elif st == "ready":
                lines.append(f"{pad}{fg(95, 190, 130)}┃{RESET} {fg(195, 202, 210)}{row}{RESET}")
            elif st == "playing":
                band = bg(28, 38, 52)
                lines.append(
                    f"{pad}{band}{fg(135, 195, 255)}┃{RESET}{band} {fg(252, 252, 255)}{row}{fill} {RESET}{BG_BLACK}"
                )
            else:
                lines.append(f"{pad}  {fg(115, 122, 130)}{row}{RESET}")
        lines.append("")

    if snippet:
        box_w = min(width, inner + 2)
        border = fg(70, 95, 125)
        bar_w = box_w - 4
        filled = int(bar_w * progress)
        bar = f"{fg(135, 195, 255)}{'━' * filled}{fg(50, 60, 74)}{'─' * (bar_w - filled)}{RESET}"
        lines.append(f"{pad}{border}┌{'─' * (box_w - 2)}┐{RESET}")
        for row in wrap_text(snippet, box_w - 4):
            pad_right = " " * max(0, box_w - 4 - len(row))
            lines.append(f"{pad}{border}│{RESET} {fg(238, 244, 252)}{row}{pad_right} {border}│{RESET}")
        lines.append(f"{pad}{border}│{RESET} {bar} {border}│{RESET}")
        lines.append(f"{pad}{border}└{'─' * (box_w - 2)}┘{RESET}")
    else:
        lines.extend(["", "", "", ""])

    return lines


def render_variant_3(states, snippet, progress, width, cols) -> list[str]:
    """Variant 3: Editorial Margin — crisp gutter marks (✓ / ▸) + heading snippet box."""
    lines = ["", ""]
    pad = "  "
    inner = width - 4

    for block in SAMPLE_DOC:
        if block["type"] == "heading":
            if block["level"] == 1:
                lines.append(f"{pad}   {BOLD}{fg(250, 245, 232)}{block['text']}{RESET}")
                lines.append(f"{pad}   {fg(214, 174, 96)}{'━' * min(len(block['text']), inner - 3)}{RESET}")
                lines.append("")
            else:
                lines.append(f"{pad}   {BOLD}{fg(224, 200, 148)}{block['text']}{RESET}")
                lines.append("")
            continue

        st = states[block["index"]]
        wrapped = wrap_text(block["text"], inner - 3)
        if st == "playing":
            lines.append(f"{pad}   {fg(90, 76, 48)}{'·' * (inner - 3)}{RESET}")
        for i, row in enumerate(wrapped):
            if st == "wait":
                gutter = "   "
                color = fg(75, 78, 82)
            elif st == "ready":
                gutter = f"{fg(105, 198, 165)}✓{RESET}  " if i == 0 else "   "
                color = fg(196, 200, 202)
            elif st == "playing":
                gutter = f"{fg(240, 198, 108)}▸{RESET}  " if i == 0 else "   "
                color = fg(255, 250, 238)
            else:
                gutter = f"{fg(82, 118, 104)}✓{RESET}  " if i == 0 else "   "
                color = fg(120, 122, 124)
            lines.append(f"{pad}{gutter}{color}{row}{RESET}")
        if st == "playing":
            lines.append(f"{pad}   {fg(90, 76, 48)}{'·' * (inner - 3)}{RESET}")
        lines.append("")

    idx = current_piece_index(states)
    if snippet:
        heading = active_heading_for(idx)
        box_w = min(width, inner + 2)
        border = fg(168, 138, 78)
        lines.append(f"{pad}{border}╭{'─' * (box_w - 2)}╮{RESET}")
        h_text = heading[: box_w - 4]
        lines.append(f"{pad}{border}│{RESET} {BOLD}{fg(240, 198, 108)}{h_text}{' ' * max(0, box_w - 4 - len(h_text))}{RESET} {border}│{RESET}")
        for row in wrap_text(snippet, box_w - 4):
            pad_right = " " * max(0, box_w - 4 - len(row))
            lines.append(f"{pad}{border}│{RESET} {fg(244, 240, 228)}{row}{pad_right} {border}│{RESET}")
        lines.append(f"{pad}{border}╰{'─' * (box_w - 2)}╯{RESET}")
    else:
        lines.extend(["", "", "", ""])

    return lines


def render_variant_4(states, snippet, progress, width, cols) -> list[str]:
    """Variant 4: Spotlight Dim — quiet background, bright framed active piece, tiny pill."""
    lines = ["", ""]
    pad = "  "
    inner = width - 4

    for block in SAMPLE_DOC:
        if block["type"] == "heading":
            if block["level"] == 1:
                lines.append(f"{pad}{BOLD}{fg(242, 244, 248)}{block['text']}{RESET}")
                lines.append("")
            else:
                lines.append(f"{pad}{BOLD}{fg(150, 156, 166)}{block['text']}{RESET}")
                lines.append("")
            continue

        st = states[block["index"]]
        wrapped = wrap_text(block["text"], inner - 4)
        if st == "playing":
            border = fg(118, 210, 180)
            box_w = inner
            lines.append(f"{pad}{border}╭{'─' * (box_w - 2)}╮{RESET}")
            for row in wrapped:
                pad_right = " " * max(0, box_w - 4 - len(row))
                lines.append(f"{pad}{border}│{RESET} {fg(255, 255, 255)}{row}{pad_right} {border}│{RESET}")
            lines.append(f"{pad}{border}╰{'─' * (box_w - 2)}╯{RESET}")
        else:
            for i, row in enumerate(wrapped):
                if st == "wait":
                    dot = "  "
                    color = fg(58, 62, 68)
                elif st == "ready":
                    dot = f"{fg(118, 210, 180)}●{RESET} " if i == 0 else "  "
                    color = fg(155, 164, 170)
                else:
                    dot = "  "
                    color = fg(78, 82, 88)
                lines.append(f"{pad}{dot}{color}{row}{RESET}")
        lines.append("")

    if snippet:
        short = snippet if len(snippet) <= inner - 6 else snippet[: inner - 9].rstrip() + "..."
        pill_w = len(short) + 6
        border = fg(82, 148, 128)
        dot_color = fg(118, 210, 180) if int(progress * 10) % 2 == 0 else fg(70, 130, 110)
        lines.append(f"{pad}{border}╭{'─' * (pill_w - 2)}╮{RESET}")
        lines.append(f"{pad}{border}│{RESET} {dot_color}●{RESET} {fg(235, 245, 240)}{short} {border}│{RESET}")
        lines.append(f"{pad}{border}╰{'─' * (pill_w - 2)}╯{RESET}")
    else:
        lines.extend(["", "", ""])

    return lines


VARIANTS = {
    1: ("Variant 1 — Soft Focus", render_variant_1),
    2: ("Variant 2 — Highlight Bar", render_variant_2),
    3: ("Variant 3 — Editorial Margin", render_variant_3),
    4: ("Variant 4 — Spotlight Dim", render_variant_4),
}


def run_variant(variant_id: int, auto: bool = False) -> None:
    label, renderer = VARIANTS[variant_id]
    width = get_width()
    cols = shutil.get_terminal_size((72, 24)).columns

    for delay, states, snippet, progress in TIMELINE:
        frame = renderer(states, snippet, progress, width, cols)
        out = [BG_BLACK, CLEAR_SCREEN]
        out.append(f"  {DIM}{fg(110, 114, 122)}{label}{RESET}{BG_BLACK}")
        for line in frame:
            out.append(paint_line(line, cols))
        sys.stdout.write("\n".join(out) + "\n")
        sys.stdout.flush()
        time.sleep(delay)

    if not auto:
        sys.stdout.write(SHOW_CURSOR)
        sys.stdout.flush()
        try:
            input(f"\n  {fg(135, 140, 148)}Press Enter to continue...{RESET}")
        except EOFError:
            pass
        sys.stdout.write(HIDE_CURSOR)
        sys.stdout.flush()


def main() -> None:
    parser = argparse.ArgumentParser(description="Preview 4 clean dark terminal reader variants.")
    parser.add_argument("--variant", type=int, choices=[1, 2, 3, 4], help="Show only one variant (1-4).")
    parser.add_argument("--auto", action="store_true", help="Advance automatically without waiting for Enter.")
    args = parser.parse_args()

    os.system("")  # Ensure ANSI escape sequences work cleanly everywhere
    sys.stdout.write(HIDE_CURSOR + BG_BLACK + CLEAR_SCREEN)
    sys.stdout.flush()

    try:
        if args.variant:
            run_variant(args.variant, auto=args.auto)
        else:
            for vid in (1, 2, 3, 4):
                run_variant(vid, auto=args.auto)
            sys.stdout.write(CLEAR_SCREEN + BG_BLACK)
            sys.stdout.write(f"\n  {BOLD}{fg(245, 245, 240)}Preview finished.{RESET}\n")
            for vid, (label, _) in VARIANTS.items():
                sys.stdout.write(f"  {fg(180, 186, 194)}{label}{RESET}\n")
            sys.stdout.write("\n")
            sys.stdout.flush()
    except KeyboardInterrupt:
        pass
    finally:
        sys.stdout.write(RESET + SHOW_CURSOR)
        sys.stdout.flush()


if __name__ == "__main__":
    main()
