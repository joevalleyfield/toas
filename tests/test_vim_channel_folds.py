import subprocess
from pathlib import Path


def test_transcript_channel_highlighting_and_folds():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [
            "vim",
            "-Nu",
            "NONE",
            "-i",
            "NONE",
            "-n",
            "-es",
            "-V1",
            "-S",
            "tests/vim/channel_folds.vim",
        ],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr + result.stdout
