from pathlib import Path    
import argparse
import numpy
import trafilatura
import torch._dynamo
import soundfile
from voxcpm import VoxCPM
import re
                                  
def download_text_from_web(url_link):
    """Download a web page and return only its main text."""
    downloaded_html = trafilatura.fetch_url(url_link)     
    if downloaded_html is None:
        raise ValueError(f"Could not download web page: {url_link}")
    main_text = trafilatura.extract(downloaded_html) 
    if main_text is None:
        raise ValueError(f"Could not find main text on page: {url_link}")
    return main_text

def read_input(user_input_path : Path | str ):
    """Read text from a file path, a web link, or a plain string."""
    input_text = ''
    if isinstance(user_input_path, Path):
        # Input not be a pdf it always a text or a webl link
        if not user_input_path.exists():
            raise FileNotFoundError(f"File not found: {user_input_path}")
        input_text = user_input_path.read_text(encoding="utf-8")
    elif isinstance(user_input_path, str):
        user_input_path = user_input_path.strip()
        if user_input_path.startswith(("https://", "http://")):
            input_text = download_text_from_web(url_link = user_input_path)
        else:
            input_text = user_input_path
    
    return input_text

def prepare_text(raw_text : str):
    """Normalize line breaks, replace fancy marks, and strip extra spaces."""
    text = raw_text.replace("\r\n","\n").replace("\r","\n")

    symbol_map = str.maketrans(
        {
            "\u201c": '"',
            "\u201d": '"',
            "\u2018": "'",
            "\u2019": "'",
            "\u2014": "-",
            "\u2013": "-",
            "\u2026": "...",
        }
    )
    text = text.translate(symbol_map)
    text = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", text)
    text = re.sub(r"[*#]", "", text)
    text = re.sub(r"[ \t]*\n[ \t]*", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"(?<!\n)\n(?!\n)"," ", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = text.strip() 

    if not text:
        raise ValueError("Input text is empty after cleaning.")

    return text

def split_into_pieces(text):
    """Split text into 250-500 character pieces without breaking sentences."""
    min_chars = 250
    max_chars = 500

    def is_higher_then_range(piece_text):
        """True when piece_text is longer than 500 characters."""
        return len(piece_text) > max_chars

    def is_lower_then_range(piece_text):
        """True when piece_text is shorter than 250 characters."""
        return len(piece_text) < min_chars

    def split_text(text, symbol, spacial_symbol):
        """Split text at punctuation while keeping marks attached and skipping numbers, ..., and short titles."""
        abbreviations_pattern = r"\b(mr|mrs|ms|dr|prof|st|e\.g|i\.e|etc|u\.s|u\.k)\.$"
        parts = []
        current = ""
        i = 0

        while i < len(text):
            matched_symbol = None
            for sym in symbol:
                if text.startswith(sym, i):
                    matched_symbol = sym
                    break

            if matched_symbol is not None:
                current += matched_symbol
                i += len(matched_symbol)
                parts.append(current)
                current = ""
                continue

            ch = text[i]
            if ch in spacial_symbol:
                current += ch
                prev_char = text[i - 1] if i > 0 else ""
                next_char = text[i + 1] if i + 1 < len(text) else ""
                is_number_mark = prev_char.isdigit() and next_char.isdigit()
                is_ellipsis = ch == "." and (prev_char == "." or next_char == ".")
                is_abbreviation = ch == "." and bool(re.search(abbreviations_pattern, current.lower()))

                if not is_number_mark and not is_ellipsis and not is_abbreviation:
                    parts.append(current)
                    current = ""
                i += 1
                continue

            current += ch
            i += 1

        if current:
            parts.append(current)

        return parts

    def clean_pieces_step(piececs):
        """Trim edge spaces from each piece and drop empty ones."""
        input_pieces = []
        for piecec in piececs: 
            piecec = piecec.strip()
            if piecec:
                input_pieces.append(piecec)

        return input_pieces

    def split_according_to_range(piececs, text , text_list):
        """Join text with the next parts in text_list until one piece fits the 250-500 range.

        1. Loop over text_list (ith_text starts at 0).
        2. Build new_text = text + next_text.
        3. Over 500: save old text, keep text_list[ith_text:], return.
        4. Under 250: keep growing text and check the next part.
        5. Between 250 and 500: save new_text, keep text_list[ith_text + 1:], return.
        6. Loop ended: save final text and return [] so the while loop stops.
        """
        for ith_text , next_text in enumerate(text_list):
            new_text = text + next_text
            # Over 500: keep old text and leave next_text (at ith_text) for the next piece.
            if is_higher_then_range(new_text):
                piececs.append(text)
                text_list = text_list[ith_text:]
                return piececs , text_list

            # Under 250: keep growing text with next_text and check the following part.
            elif is_lower_then_range(new_text):
                text = new_text
                continue 
            # Between 250 and 500: save new_text and skip next_text since it is already used.
            else:
                piececs.append(new_text)
                text_list = text_list[ith_text + 1:]

                return piececs, text_list

        # Reached the end: save the last text and return [] to stop the while loop.
        piececs.append(text)
        return piececs , []


    splited_text_list = split_text(text, symbol = ("\n\n", "?", "!"), spacial_symbol = (",", "."))

    text_list = list(splited_text_list)
    piececs = []
    
    # Each turn takes the first part as text and passes the rest as text_list.
    # split_according_to_range returns the updated piececs and whatever parts are still unused.
    while len(text_list) != 0:
        piececs, text_list = split_according_to_range(
            piececs = piececs, 
            text = text_list[0], 
            text_list = text_list[1:]
        )

    input_pieces = clean_pieces_step(piececs)
    return input_pieces
                
def load_voice_sample(voice_sample_path):

    path = Path(voice_sample_path)
    if not path.exists():
        raise FileNotFoundError(f"Voice sample not found: {path}") 

    if path.suffix.lower() not in (".wav", ".flac"):
        raise ValueError(f"Use a .wav or .flac voice sample, got: {path.suffix}")

    duration = soundfile.info(path).duration
    if duration < 3 or duration > 30:
        raise ValueError(f"Voice sample must be 3 to 30 seconds, got {duration:.1f}s")

    return str(path)

def load_model(model_name: str):
    torch._dynamo.config.suppress_errors = True 
    torch._dynamo.config.disable = True

    model_id = model_name
    try:
        import json
        import torch
        if torch.cuda.is_available() and "T4" in torch.cuda.get_device_name(0):
            from huggingface_hub import snapshot_download
            local_dir = Path(snapshot_download(model_name))
            cfg_path = local_dir / "config.json"
            if cfg_path.exists():
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                changed = False
                for key in ("dtype", "torch_dtype"):
                    if cfg.get(key) == "bfloat16":
                        cfg[key] = "float16"
                        changed = True
                if changed:
                    real_cfg = cfg_path.resolve()
                    real_cfg.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
            model_id = str(local_dir)
    except Exception:
        model_id = model_name

    model = VoxCPM.from_pretrained(
        hf_model_id = model_id, 
        load_denoiser = True, 
        optimize = False, 
        device = "auto"
    )
    return model 

def add_style(input_piece: str, style: str ) -> str:
    clean_style = style.strip() 
    if not clean_style:
        return input_piece 

    return f"({clean_style}) {input_piece}"

def generate_sound(styled_piece: str, voice_sample: str, model):

    sound_piece = model.generate(
        text = styled_piece, 
        reference_wav_path=voice_sample, 
        denoise = True,
        cfg_value=2.0, 
        inference_timesteps=20, 
        retry_badcase = True
    )
    return sound_piece

def join_sound_pieces(sound_pieces: list, sample_rate: int = 48000, pause_seconds: float = 0.25 ):
    if not sound_pieces:
        raise ValueError("No sound piececs to join.")

    gap_length = int(sample_rate * pause_seconds)
    silence = numpy.zeros(gap_length, dtype = sound_pieces[0].dtype)

    parts_with_gaps = []
    for index, piece in enumerate(sound_pieces):
        parts_with_gaps.append(piece)
        if index < len(sound_pieces) -1:
            parts_with_gaps.append(silence)

    full_sound = numpy.concatenate(parts_with_gaps)
    return full_sound

def save_sound(full_sound, output_path :Path | str, sample_rate: int = 48000) -> str:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    soundfile.write(str(path), full_sound,sample_rate)
    return str(path)

def parse_args():
    """Read voice_sample_path, user_input, and output_path from the command line."""
    parser = argparse.ArgumentParser(description="Convert text, a text file, or a web link into your voice.")
    parser.add_argument("--voice_sample_path", required=True, help="Path to your 3-30 second .wav or .flac voice sample.")
    parser.add_argument("--user_input", required=True, help="Text to speak, a text file path, or a web link.")
    parser.add_argument("--output_dir", required=True, help="Path where the final sound file will be saved.")
    return parser.parse_args()

def main():
    args = parse_args()
    voice_sample_path = args.voice_sample_path

    user_input_path = args.user_input
    cleaned_input = user_input_path.strip()
    if not cleaned_input.startswith(("https://", "http://")):
        try:
            candidate_path = Path(cleaned_input)
            if candidate_path.is_file():
                user_input_path = candidate_path
        except OSError:
            pass

    raw_text = read_input(user_input_path)
    clean_text = prepare_text(raw_text)
    text_pieces = split_into_pieces(clean_text)

    voice_sample = load_voice_sample(voice_sample_path)
    model =load_model("openbmb/VoxCPM2")
    sample_rate = getattr(getattr(model, "tts_model", None), "sample_rate", 48000)

    sound_pieces = [] 

    for index, input_piece in enumerate(text_pieces):
        styled_piece = add_style(input_piece, style = "slow, calm, polite tone")
        sound_piece = generate_sound(styled_piece, voice_sample, model)

        save_sound(
            sound_piece,
            output_path = Path(args.output_dir) / f"sound_piece_{index}.wav",
            sample_rate = sample_rate,
        )
        sound_pieces.append(sound_piece)

    full_sound = join_sound_pieces(
        sound_pieces,
        sample_rate = sample_rate,
        pause_seconds = 0.25
    )
    save_sound(full_sound, Path(args.output_dir) / "full_output.wav", sample_rate = sample_rate)

if __name__ == "__main__":
    main()
