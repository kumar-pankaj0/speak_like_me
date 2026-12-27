#!/usr/bin/env python3
"""Connects reader_ui.py, main.py text logic, Colab T4, and Termux audio playback."""

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_DIR = HERE.parents[1]
OUTPUT_DIR = PROJECT_DIR / "output"
SESSION_NAME = "work"
REPO_URL = "https://github.com/kumar-pankaj0/speak_like_me.git"
REMOTE_REPO = "/content/speak_like_me"
REMOTE_VOICE = f"{REMOTE_REPO}/voice_sample/speak_like_me_sample.wav"
REMOTE_OUT = "/content/output"

sys.path.insert(0, str(HERE))
from reader_ui import ReaderUI, build_blocks, prompt_input, read_key  # noqa: E402


def _load_text_helpers():
    """Load prepare_text and split_into_pieces from main.py without importing GPU libraries."""
    src = (HERE / "main.py").read_text(encoding="utf-8")
    ns = {"re": re}
    start = src.index("def prepare_text")
    end = src.index("def load_voice_sample")
    exec(src[start:end], ns)
    return ns["prepare_text"], ns["split_into_pieces"]


prepare_text, split_into_pieces = _load_text_helpers()


def _run(cmd: list[str], input_text: str | None = None, timeout: int | None = None) -> subprocess.CompletedProcess:
    """Run a shell command quietly so colab logs never draw over the black UI."""
    return subprocess.run(
        cmd,
        input=input_text,
        text=True,
        capture_output=True,
        timeout=timeout,
    )


def _colab_exec(code: str, env: dict[str, str] | None = None, timeout: int = 0, retries: int = 1) -> subprocess.CompletedProcess:
    cmd = ["colab", "exec", "-s", SESSION_NAME, "--timeout", str(timeout)]
    if env:
        for k, v in env.items():
            cmd.extend(["--env", f"{k}={v}"])
    last = None
    for attempt in range(retries + 1):
        last = _run(cmd, input_text=code)
        if last.returncode == 0:
            return last
        if attempt < retries:
            time.sleep(5)
    return last


def ensure_colab_session(ui: ReaderUI) -> None:
    check = _run(["colab", "status", "-s", SESSION_NAME])
    if check.returncode == 0:
        return

    ui.set_activity("starting")
    created = _run(["colab", "new", "-s", SESSION_NAME, "--gpu", "T4"])
    if created.returncode != 0:
        raise RuntimeError("Could not start the Colab T4 session. Check colab login and try again.")

    ui.set_activity("installing")
    installed = _run(["colab", "install", "-s", SESSION_NAME, "voxcpm", "soundfile", "trafilatura"])
    if installed.returncode != 0:
        raise RuntimeError("Could not install voice libraries on Colab.")


def sync_repo_on_colab(ui: ReaderUI) -> None:
    ui.set_activity("syncing")
    code = f"""
import os
import subprocess

if not os.path.exists({REMOTE_REPO!r}):
    subprocess.run(["git", "clone", {REPO_URL!r}, {REMOTE_REPO!r}], check=True)
else:
    subprocess.run(["git", "-C", {REMOTE_REPO!r}, "pull"], check=True)
"""
    res = _colab_exec(code, retries=2)
    if res.returncode != 0:
        raise RuntimeError("Could not sync GitHub repository on Colab.")


def fetch_web_markdown(url: str) -> str:
    """Fetch clean markdown text (keeping headings) using trafilatura on Colab."""
    code = """
import os, json, trafilatura
url = os.environ["WEB_URL"]
html = trafilatura.fetch_url(url)
if html is None:
    raise ValueError("Could not download web page.")
text = trafilatura.extract(html, output_format="markdown")
if text is None:
    raise ValueError("Could not find main text on web page.")
print("___TEXT_START___")
print(json.dumps(text))
"""
    res = _colab_exec(code, env={"WEB_URL": url}, retries=1)
    if res.returncode != 0 or "___TEXT_START___" not in res.stdout:
        raise RuntimeError("Could not load this web page. Check the link and try again.")
    payload = res.stdout.split("___TEXT_START___", 1)[1].strip().splitlines()[0]
    return json.loads(payload)


def resolve_input_local(raw_input: str) -> tuple[str, str]:
    """Return (kind, text_or_url) where kind is 'url' or 'text'."""
    cleaned = raw_input.strip()
    if cleaned.startswith(("https://", "http://")):
        return "url", cleaned
    try:
        candidate = Path(cleaned).expanduser()
        if candidate.is_file():
            return "text", candidate.read_text(encoding="utf-8")
    except OSError:
        pass
    return "text", raw_input


def start_remote_job(user_text: str) -> None:
    code = """
import os
import shutil
import subprocess
from pathlib import Path

out_dir = Path(os.environ["REMOTE_OUT"])
if out_dir.exists():
    shutil.rmtree(out_dir)
out_dir.mkdir(parents=True, exist_ok=True)

main_py = os.environ["MAIN_PY"]
user_input = os.environ["USER_INPUT"]
voice_sample = os.environ["VOICE_SAMPLE"]
log_file = str(out_dir / "job.log")
done_flag = str(out_dir / "done.flag")
error_flag = str(out_dir / "error.flag")

runner = (
    'python3 "$1" --voice_sample_path "$2" --user_input "$3" --output_dir "$4" '
    '> "$5" 2>&1 && touch "$6" || touch "$7"'
)

proc = subprocess.Popen(
    ["sh", "-c", runner, "_", main_py, voice_sample, user_input, str(out_dir), log_file, done_flag, error_flag],
    start_new_session=True,
)
(out_dir / "job.pid").write_text(str(proc.pid), encoding="utf-8")
print(f"pid={proc.pid}")
"""
    res = _colab_exec(
        code,
        env={
            "REMOTE_OUT": REMOTE_OUT,
            "MAIN_PY": f"{REMOTE_REPO}/src/speak_like_me/main.py",
            "USER_INPUT": user_text,
            "VOICE_SAMPLE": REMOTE_VOICE,
        },
        retries=1,
    )
    if res.returncode != 0:
        raise RuntimeError("Could not start voice generation on Colab.")


def play_and_wait(audio_path: Path) -> None:
    """Play a sound file via termux-media-player and wait until playback finishes."""
    _run(["termux-media-player", "play", str(audio_path)])
    time.sleep(0.6)
    while True:
        info = _run(["termux-media-player", "info"])
        if "Status: Playing" not in info.stdout:
            break
        time.sleep(0.4)


def run_once(raw_input: str) -> str:
    """Run one full text-to-voice session inside ReaderUI. Returns 'n' (new) or 'q' (quit)."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for old_file in OUTPUT_DIR.glob("sound_piece_*.wav"):
        old_file.unlink(missing_ok=True)
    (OUTPUT_DIR / "full_output.wav").unlink(missing_ok=True)

    kind, value = resolve_input_local(raw_input)

    with ReaderUI() as ui:
        try:
            short_note = value if len(value) <= 120 else value[:117] + "..."
            ui.set_loading(short_note, activity="loading text")

            if kind == "url":
                ensure_colab_session(ui)
                sync_repo_on_colab(ui)
                display_text = fetch_web_markdown(value)
                voice_text = prepare_text(display_text)
                text_pieces = split_into_pieces(voice_text)
                blocks = build_blocks(display_text, text_pieces)
                ui.set_document(blocks, activity="processing")
            else:
                display_text = value
                voice_text = prepare_text(display_text)
                text_pieces = split_into_pieces(voice_text)
                blocks = build_blocks(display_text, text_pieces)
                ui.set_document(blocks, activity="processing")
                ensure_colab_session(ui)
                sync_repo_on_colab(ui)
                ui.set_activity("processing")

            start_remote_job(voice_text)
        except Exception as exc:
            ui.set_error(str(exc))
            while True:
                key = read_key()
                if key in ("n", "q"):
                    return key

        ready_queue: queue.Queue = queue.Queue()
        remote_error: list[str] = []

        def downloader() -> None:
            next_idx = 0
            while True:
                listing = _run(["colab", "ls", "-s", SESSION_NAME, "content/output"])
                remote_files = listing.stdout if listing.returncode == 0 else ""

                if "error.flag" in remote_files:
                    log_path = OUTPUT_DIR / "job.log"
                    _run(["colab", "download", "-s", SESSION_NAME, f"{REMOTE_OUT}/job.log", str(log_path)])
                    msg = f"Voice generation failed. Check {log_path}"
                    remote_error.append(msg)
                    ready_queue.put(("error", msg))
                    return

                piece_name = f"sound_piece_{next_idx}.wav"
                if piece_name in remote_files:
                    local_piece = OUTPUT_DIR / piece_name
                    dl = _run(["colab", "download", "-s", SESSION_NAME, f"{REMOTE_OUT}/{piece_name}", str(local_piece)])
                    if dl.returncode == 0 and local_piece.exists():
                        if ui.states.get(next_idx) == "wait":
                            ui.set_state(next_idx, "ready")
                        ready_queue.put(("piece", next_idx, local_piece))
                        next_idx += 1
                        continue

                if "done.flag" in remote_files:
                    _run(
                        [
                            "colab",
                            "download",
                            "-s",
                            SESSION_NAME,
                            f"{REMOTE_OUT}/full_output.wav",
                            str(OUTPUT_DIR / "full_output.wav"),
                        ]
                    )
                    ui.set_activity("")
                    ready_queue.put(("done", None))
                    return

                time.sleep(2.0)

        dl_thread = threading.Thread(target=downloader, daemon=True)
        dl_thread.start()

        while True:
            item = ready_queue.get()
            tag = item[0]
            if tag == "error":
                ui.set_error(item[1])
                while True:
                    key = read_key()
                    if key in ("n", "q"):
                        return key
            if tag == "done":
                break
            _, idx, local_piece = item
            ui.set_state(idx, "playing")
            ui.set_speaking(text_pieces[idx] if idx < len(text_pieces) else "")
            play_and_wait(local_piece)
            ui.set_state(idx, "done")

        dl_thread.join(timeout=1.0)
        ui.set_finished()

        full_audio = OUTPUT_DIR / "full_output.wav"
        while True:
            key = read_key()
            if key == "r":
                if full_audio.exists():
                    ui.set_speaking("Replaying...")
                    play_and_wait(full_audio)
                    ui.set_finished()
                else:
                    saved_pieces = sorted(
                        OUTPUT_DIR.glob("sound_piece_*.wav"),
                        key=lambda p: int(p.stem.split("_")[-1]),
                    )
                    for p in saved_pieces:
                        play_and_wait(p)
                    ui.set_finished()
            elif key in ("n", "q"):
                return key


def main() -> None:
    try:
        while True:
            user_input = prompt_input()
            if not user_input:
                break
            action = run_once(user_input)
            if action == "q":
                break
    except KeyboardInterrupt:
        pass

    try:
        answer = input(f"Stop Colab session '{SESSION_NAME}'? (y/n): ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = "n"
    if answer == "y":
        subprocess.run(["colab", "stop", "-s", SESSION_NAME])


if __name__ == "__main__":
    main()
