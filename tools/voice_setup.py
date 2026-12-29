"""One-time, resumable installation. The server never downloads speech models."""

import os
from hashlib import file_digest
from pathlib import Path

import httpx

from app.voice_model import FILES, MODEL_DIR, REPO, REVISION

ROOT = Path(__file__).resolve().parents[1]


def verified(path, name):
    if not path.is_file():
        return False
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest() == FILES[name]


def download(client, dest):
    name = dest.name
    temp = dest.with_name(name + ".part")
    offset = temp.stat().st_size if temp.exists() else 0
    url = f"https://huggingface.co/{REPO}/resolve/{REVISION}/{name}"
    headers = {"Range": f"bytes={offset}-"} if offset else {}
    print(f"Downloading {name} from byte {offset}", flush=True)
    with client.stream("GET", url, headers=headers) as response:
        if response.status_code == 416 and offset:
            # A previous run could have stopped between downloading and renaming.
            if verified(temp, name):
                os.replace(temp, dest)
                return
            temp.unlink()
            raise SystemExit(f"Invalid partial download of {name}. Run setup again.")
        if response.status_code == 206 and response.headers.get(
            "content-range", ""
        ).startswith(f"bytes {offset}-"):
            mode = "ab"
        elif response.status_code == 200:
            mode = "wb"
        else:
            raise SystemExit(f"Download failed {name}: HTTP {response.status_code}")
        with temp.open(mode) as output:
            for chunk in response.iter_bytes(262144):
                output.write(chunk)
                if name == "model.bin" and output.tell() % (32 * 1024**2) < len(chunk):
                    print(f"  {output.tell() // 1024**2} MiB", flush=True)
    if not verified(temp, name):
        temp.unlink()
        raise SystemExit(f"Checksum mismatch for {name}. Run setup again.")
    os.replace(temp, dest)


def install():
    folder = ROOT / "var" / MODEL_DIR
    folder.mkdir(parents=True, exist_ok=True)
    try:
        with httpx.Client(follow_redirects=True, timeout=120) as client:
            for filename in FILES:
                dest = folder / filename
                if not verified(dest, filename):
                    if (ROOT / "offline").is_dir():
                        raise SystemExit(
                            f"Missing or damaged {filename}. Extract the full ZIP again."
                        )
                    download(client, dest)
    except httpx.HTTPError as error:
        raise SystemExit(
            "Download interrupted. Run setup_voice.bat again to resume."
        ) from error
    from faster_whisper import WhisperModel

    WhisperModel(str(folder), device="cpu", compute_type="int8", local_files_only=True)
    print("Offline Whisper large-v3-turbo is ready. Restart start.bat.")


if __name__ == "__main__":
    install()
