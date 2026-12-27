#!/usr/bin/env python3
"""Full live preview of Variant 1 (Soft Focus) covering every real screen state.

Standard Python library only (no extra packages required).
"""

import os
import shutil
import sys
import textwrap
import time

# ANSI helpers (24-bit truecolor on pure black background)
RESET = "\033[0m"
HIDE_CURSOR = "\033[?25l"
SHOW_CURSOR = "\033[?25h"
CLEAR_SCREEN = "\033[2J\033[H"
BG_BLACK = "\033[48;2;0;0;0m"
BOLD = "\033[1m"
DIM = "\033[2m"

SPINNER = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


def fg(r: int, g: int, b: int) -> str:
    return f"\033[38;2;{r};{g};{b}m"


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


def get_width() -> int:
    cols = shutil.get_terminal_size((72, 24)).columns
    return max(44, min(cols - 4, 74))


def wrap_text(text: str, width: int) -> list[str]:
    return textwrap.wrap(text, width=width) or [""]


def draw_frame(lines: list[str]) -> None:
    out = [BG_BLACK, CLEAR_SCREEN]
    for line in lines:
        out.append(f"{BG_BLACK}{line}{RESET}{BG_BLACK}\033[K")
    sys.stdout.write("\n".join(out) + "\n")
    sys.stdout.flush()


def right_corner_indicator(width: int, frame_idx: int, label: str = "processing", color=None) -> str:
    """Small calm spinner aligned cleanly to the bottom-right edge."""
    if not label:
        return ""
    spin = SPINNER[frame_idx % len(SPINNER)]
    c = color if color is not None else fg(140, 148, 160)
    plain = f"{spin} {label}"
    left_space = max(0, width - len(plain))
    return f"  {' ' * left_space}{c}{spin}{RESET} {fg(118, 124, 134)}{label}{RESET}"


def render_doc_lines(states: dict[int, str], width: int) -> list[str]:
    """Render the clean Variant 1 document with headings and piece states."""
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
            elif st == "retrying":
                marker = f"{fg(235, 165, 95)}↻{RESET} " if i == 0 else "  "
                color = fg(210, 175, 135)
            else:  # done
                marker = f"{fg(90, 130, 105)}·{RESET} " if i == 0 else "  "
                color = fg(125, 132, 138)
            lines.append(f"{pad}{marker}{color}{row}{RESET}")
        lines.append("")

    return lines


def render_bottom_box(snippet: str | None, width: int, tone: str = "speak") -> list[str]:
    """Small rounded bottom box for the active spoken line or a calm notice."""
    if not snippet:
        return ["", "", ""]

    pad = "  "
    box_w = min(width, width - 2)
    if tone == "error":
        border = fg(185, 105, 105)
        lead_char = f"{fg(225, 125, 125)}!{RESET} "
        text_color = fg(238, 210, 210)
    elif tone == "keys":
        border = fg(72, 78, 86)
        lead_char = ""
        text_color = fg(168, 174, 182)
    else:
        border = fg(95, 102, 112)
        lead_char = f"{fg(245, 205, 120)}▸{RESET} "
        text_color = fg(245, 240, 228)

    lead_len = 2 if lead_char else 0
    lines = [f"{pad}{border}╭{'─' * (box_w - 2)}╮{RESET}"]
    for i, row in enumerate(wrap_text(snippet, box_w - 4 - lead_len)):
        lead = lead_char if i == 0 else ("  " if lead_len else "")
        pad_right = " " * max(0, box_w - 4 - lead_len - len(row))
        lines.append(f"{pad}{border}│{RESET} {lead}{text_color}{row}{pad_right} {border}│{RESET}")
    lines.append(f"{pad}{border}╰{'─' * (box_w - 2)}╯{RESET}")
    return lines


def animate_steps(seconds: float, build_fn) -> None:
    """Animate smoothly at ~10 fps so the bottom-right spinner glides calmly."""
    steps = max(1, int(seconds * 10))
    for i in range(steps):
        draw_frame(build_fn(i))
        time.sleep(0.1)


def screen_input_prompt(width: int) -> None:
    """State 1: Clean initial input screen."""
    pad = "  "
    box_w = min(width, width - 2)
    border = fg(95, 102, 112)
    typed = "https://example.com/quiet-speech"

    def build(i: int) -> list[str]:
        shown = typed[: min(len(typed), i + 4)]
        cursor = "▌" if (i // 4) % 2 == 0 else " "
        lines = ["", "", "", ""]
        lines.append(f"{pad}{fg(180, 186, 194)}Paste text, a file path, or a web link{RESET}")
        lines.append("")
        lines.append(f"{pad}{border}╭{'─' * (box_w - 2)}╮{RESET}")
        row = f"{shown}{cursor}"
        pad_right = " " * max(0, box_w - 4 - len(row))
        lines.append(f"{pad}{border}│{RESET} {fg(248, 248, 245)}{row}{pad_right} {border}│{RESET}")
        lines.append(f"{pad}{border}╰{'─' * (box_w - 2)}╯{RESET}")
        lines.append("")
        lines.append(f"{pad}{DIM}{fg(95, 100, 108)}Enter to start{RESET}")
        return lines

    animate_steps(2.2, build)


def screen_loading_text(width: int) -> None:
    """State 2: Fetching web page or reading file."""
    pad = "  "

    def build(i: int) -> list[str]:
        lines = ["", "", "", ""]
        lines.append(f"{pad}{fg(120, 126, 134)}https://example.com/quiet-speech{RESET}")
        lines.extend(["", "", "", "", "", ""])
        lines.append(right_corner_indicator(width, i, "loading text"))
        return lines

    animate_steps(1.6, build)


def screen_doc_sequence(width: int) -> None:
    """States 3-8: Waiting, ready, speaking + background work, retry, done, notice."""
    # State 3: Text shown, piece 1 processing
    animate_steps(
        1.6,
        lambda i: render_doc_lines({0: "wait", 1: "wait", 2: "wait"}, width)
        + render_bottom_box(None, width)
        + [right_corner_indicator(width, i, "processing")],
    )

    # State 4: Piece 1 ready (green dot) before audio starts
    animate_steps(
        1.0,
        lambda i: render_doc_lines({0: "ready", 1: "wait", 2: "wait"}, width)
        + render_bottom_box(None, width)
        + [right_corner_indicator(width, i, "processing")],
    )

    # State 5: Piece 1 speaking while Piece 2 is processing in the background
    animate_steps(
        1.9,
        lambda i: render_doc_lines({0: "playing", 1: "wait", 2: "wait"}, width)
        + render_bottom_box("Speaking slowly gives your mind time to pick simple, clear words.", width)
        + [right_corner_indicator(width, i, "processing")],
    )

    # State 6: Piece 2 turns ready while Piece 1 finishes speaking
    animate_steps(
        1.8,
        lambda i: render_doc_lines({0: "playing", 1: "ready", 2: "wait"}, width)
        + render_bottom_box("When each sentence has breathing room, listeners understand ideas...", width)
        + [right_corner_indicator(width, i, "processing")],
    )

    # State 7: Piece 2 speaking while Piece 3 briefly retries (real edge case)
    animate_steps(
        1.6,
        lambda i: render_doc_lines({0: "done", 1: "playing", 2: "retrying"}, width)
        + render_bottom_box("A short pause after a thought lets the previous idea settle.", width)
        + [right_corner_indicator(width, i, "retrying", color=fg(235, 165, 95))],
    )

    # State 8: Piece 3 turns ready while Piece 2 finishes; background work stops cleanly
    animate_steps(
        1.7,
        lambda i: render_doc_lines({0: "done", 1: "playing", 2: "ready"}, width)
        + render_bottom_box("Polite tone and steady pace turn long text into something easy...", width)
        + [right_corner_indicator(width, i, "")],
    )

    # State 9: Piece 3 speaking with empty quiet bottom-right corner (nothing processing)
    animate_steps(
        2.0,
        lambda i: render_doc_lines({0: "done", 1: "done", 2: "playing"}, width)
        + render_bottom_box("...while the next piece is prepared quietly in the background.", width)
        + [""],
    )

    # State 10: All finished with quiet single-key bottom box
    animate_steps(
        2.4,
        lambda i: render_doc_lines({0: "done", 1: "done", 2: "done"}, width)
        + render_bottom_box("r  replay     n  new text     q  quit", width, tone="keys")
        + [""],
    )

    # State 11: Brief example of a calm error notice (e.g. broken web link)
    animate_steps(
        2.4,
        lambda i: ["", "", "", ""]
        + render_bottom_box("Could not load this web page. Check the link and try again.", width, tone="error")
        + ["", f"  {fg(135, 140, 148)}n  new text     q  quit{RESET}"],
    )


def main() -> None:
    os.system("")
    width = get_width()
    sys.stdout.write(HIDE_CURSOR + BG_BLACK + CLEAR_SCREEN)
    sys.stdout.flush()

    try:
        screen_input_prompt(width)
        screen_loading_text(width)
        screen_doc_sequence(width)
    except KeyboardInterrupt:
        pass
    finally:
        sys.stdout.write(RESET + SHOW_CURSOR + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
