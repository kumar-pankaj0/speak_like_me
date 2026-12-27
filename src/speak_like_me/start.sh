#!/usr/bin/env bash 

set -euo pipefail

PROJECT_DIR="./speak_like_me"
VOICE_SAMPLE="/content/speak_like_me/voice_sample/speak_like_me_sample.wav"
OUTPUT_DIR="$PROJECT_DIR/output"
USER_INPUT=""

ask_user_input() {
    local result_file 
    result_file=$(mktemp)

    # those python -c 'code' arg1, args2 those goes to argv[1], and argv[2]
    python3 -c '
import sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from reader_ui import prompt_input
value = prompt_input()
Path(sys.argv[2]).write_text(value, encoding="utf-8")
' "$PROJECT_DIR/src/speak_like_me" "$result_file" 

    USER_INPUT=$(cat "$result_file")
    rm -f "$result_file"

    if [[ -z "$USER_INPUT" ]]; then 
        echo "No input given" >&2
        exit 1 
    fi
}

ensure_colab_session() {
    local session_work="$1" 

    if colab status -s "$session_work" >/dev/null 2>&1; then 
        echo "Reusing running session : $session_work" 
        return 0 
    fi 

    echo "Creating now T4 session: $session_work" 
    colab new -s "$session_work" --gpu T4
    colab install -s "$session_work" voxcpm soundfile trafilatura
}  

sync_repo_on_colab() {
    local session_name="$1"
    colab exec -s "$session_name" <<'EOF'
import os
import subprocess

if not os.path.exists('/content/speak_like_me'):
    subprocess.run(
        ['git', 'clone', 'https://github.com/kumar-pankaj0/speak_like_me.git', '/content/speak_like_me'],
        check=True
    )
else:
    subprocess.run(
        ['git', '-C', '/content/speak_like_me', 'pull'],
        check=True
    )
EOF
}
start_remote_job() {
    local session_name="$1"
    local user_input="$2"
    local voice_sample="$3"
    local remote_out="/content/output"

    colab exec -s "$session_name" \
        --timeout 0 \
        --env USER_INPUT="$user_input" \
        --env VOICE_SAMPLE="$voice_sample" \
        --env REMOTE_OUT="$remote_out" <<'EOF'
import os
import shutil
import subprocess
from pathlib import Path

out_dir = Path(os.environ["REMOTE_OUT"])
if out_dir.exists():
    shutil.rmtree(out_dir)

out_dir.mkdir(parents=True, exist_ok=True)

main_py = "/content/speak_like_me/src/speak_like_me/main.py"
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
print(f"Started job pid={proc.pid}")
EOF
}

watch_download_and_play() {
    local session_name="$1"
    local output_dir="$2"
    local remote_out="/content/output"
    local next_index=0

    mkdir -p "$output_dir"
    rm -f "$output_dir"/sound_piece_*.wav "$output_dir/full_output.wav"

    while true; do
        local remote_files
        remote_files=$(colab ls -s "$session_name" content/output 2>/dev/null || true)

        if echo "$remote_files" | grep -Fq "error.flag"; then
            colab download -s "$session_name" "$remote_out/job.log" "$output_dir/job.log" >/dev/null 2>&1 || true
            echo "Generation failed. Check $output_dir/job.log" >&2
            return 1
        fi

        local piece_name="sound_piece_${next_index}.wav"
        if echo "$remote_files" | grep -Fq "$piece_name"; then
            local local_piece="$output_dir/$piece_name"
            colab download -s "$session_name" "$remote_out/$piece_name" "$local_piece"

            termux-media-player play "$local_piece" >/dev/null 2>&1
            sleep 0.5
            while termux-media-player info 2>/dev/null | grep -Fq "Status: Playing"; do
                sleep 0.5
            done

            next_index=$((next_index + 1))
            continue
        fi

        if echo "$remote_files" | grep -Fq "done.flag"; then
            colab download -s "$session_name" "$remote_out/full_output.wav" "$output_dir/full_output.wav" >/dev/null 2>&1 || true
            break
        fi

        sleep 2
    done
}

finish_menu() {
    local session_name="$1"
    local output_dir="$2"
    local full_audio="$output_dir/full_output.wav"

    while true; do
        read -r -p "[r] replay  [n] new text  [q] quit: " choice
        case "$choice" in
            r|R)
                if [[ -f "$full_audio" ]]; then
                    termux-media-player play "$full_audio" >/dev/null 2>&1
                    sleep 0.5
                    while termux-media-player info 2>/dev/null | grep -Fq "Status: Playing"; do
                        sleep 0.5
                    done
                else
                    echo "No full_output.wav found in $output_dir" >&2
                fi
                ;;
            n|N)
                return 0
                ;;
            q|Q)
                read -r -p "Stop Colab session '$session_name'? (y/n): " stop_choice
                if [[ "$stop_choice" == "y" || "$stop_choice" == "Y" ]]; then
                    colab stop -s "$session_name"
                fi
                exit 0
                ;;
            *)
                echo "Please press r, n, or q."
                ;;
        esac
    done
}

main() {
    while true; do
        ask_user_input
        ensure_colab_session "work"
        sync_repo_on_colab "work"
        start_remote_job "work" "$USER_INPUT" "$VOICE_SAMPLE"
        watch_download_and_play "work" "$OUTPUT_DIR" || true
        finish_menu "work" "$OUTPUT_DIR"
    done
}

main
