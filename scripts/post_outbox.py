"""Copy what a build made into a folder that syncs to my phone.

Every post and video used to reach the phone by email. This copies the
finished files (slides, the X card, videos, captions) into one folder, and
whatever keeps that folder in step with the cloud does the rest. Google Drive
for desktop, OneDrive, it does not matter: this script only ever writes files
to a folder on this machine. It holds no account, no key and no login, and
cannot read or delete anything in the drive.

Where the folder is, first one found:

    the PRIORLINE_OUTBOX environment variable
    one line in marketing/.cache/outbox.txt
    a folder called "PriorLine Outbox" in Google Drive for desktop's My Drive

If none of those exists nothing is copied and the build says so once.

    python scripts/post_outbox.py marketing/social/posts/2026-11-26-thanksgiving
"""

from __future__ import annotations

import os
import shutil
import string
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEPT = ROOT / "marketing" / ".cache" / "outbox.txt"
NAME = "PriorLine Outbox"
SEND = (".png", ".mp4", ".txt")
SKIP = ("posted.json",)


def where() -> Path | None:
    env = os.environ.get("PRIORLINE_OUTBOX")
    if env:
        return Path(env)
    if KEPT.exists():
        line = KEPT.read_text(encoding="utf-8-sig").strip()
        if line:
            return Path(line)
    for letter in string.ascii_uppercase[3:]:
        drive = Path(f"{letter}:/My Drive")
        if drive.is_dir():
            return drive / NAME
    return None


def unfit(mp4) -> str | None:
    """Why this video may not go to the outbox, or None. The rule itself is in
    marketing_intel.unfit: one place decides what may be said."""
    said = Path(mp4).with_suffix(".txt")
    if not said.exists():
        return None
    try:
        import marketing_intel
        return marketing_intel.unfit(said.read_text(encoding="utf-8"))
    except Exception:   # noqa: BLE001
        return None


def belongs(mp4) -> tuple[str, ...]:
    """The files that are one video: itself, its captions and its script."""
    stem = Path(mp4).stem
    return (f"{stem}.mp4", f"{stem}-caption.txt", f"{stem}-x-caption.txt", f"{stem}.txt")


def hold(mp4, why: str) -> int:
    """Take a video that is already in the outbox back out of it, into a
    folder called HELD beside it, with a note saying why. Nothing is deleted."""
    box = where()
    mp4 = Path(mp4)
    if box is None:
        return 0
    src = box / mp4.parent.name
    held = box / "HELD - do not post" / mp4.parent.name
    n = 0
    # Its own three files and nothing else. Matching on how the name starts
    # took video-receipt-chiefs-bills out with video-receipt.
    for name in belongs(mp4):
        f = src / name
        if f.is_file():
            held.mkdir(parents=True, exist_ok=True)
            shutil.move(str(f), str(held / f.name))
            n += 1
    if n:
        (held / (mp4.stem + "-WHY.txt")).write_text(why + "\n", encoding="utf-8")
    return n


def send(folder) -> int:
    """Copy a post folder's finished files into the outbox, under its own name."""
    folder = Path(folder)
    box = where()
    if box is None:
        print("  no outbox folder set, so nothing was copied to the phone "
              "(see scripts/post_outbox.py)")
        return 0
    try:
        out = box / folder.name
        out.mkdir(parents=True, exist_ok=True)
        n = 0
        # A video whose words are not fit to post takes its caption with it.
        held = {f.stem: unfit(f) for f in folder.glob("*.mp4")}
        held = {k: v for k, v in held.items() if v}
        for stem_, why in held.items():
            print(f"  held back: {stem_}.mp4 ({why})")
            hold(folder / f"{stem_}.mp4", why)
        for f in sorted(folder.iterdir()):
            if any(f.name in belongs(folder / f"{k}.mp4") for k in held):
                continue
            # The words to read over a video are for building it, not posting it.
            # The caption written for each video is for posting and does go.
            script = (f.suffix == ".txt" and f.stem.startswith("video-")
                      and not f.stem.endswith("-caption"))
            if f.is_file() and f.suffix in SEND and f.name not in SKIP and not script:
                target = out / f.name
                if (not target.exists() or target.stat().st_size != f.stat().st_size
                        or target.stat().st_mtime < f.stat().st_mtime):
                    shutil.copy2(f, target)
                    n += 1
        print(f"  {n} file(s) copied to {out}")
        return n
    except OSError as err:
        print(f"  could not copy to the outbox at {box}: {err}")
        return 0


def selftest(tmp) -> None:
    """Holding one video takes its own three files and leaves its neighbour."""
    tmp = Path(tmp)
    os.environ["PRIORLINE_OUTBOX"] = str(tmp / "box")
    folder = tmp / "2026-11-26-receipt"
    folder.mkdir()
    bad = "This was one of our elite picks, and those have been right 58 percent of the time."
    for stem, said in (("video-receipt", bad), ("video-receipt-chiefs-bills", "Two picks.")):
        (folder / f"{stem}.mp4").write_bytes(b"x")
        (folder / f"{stem}.txt").write_text(said, encoding="utf-8")
        (folder / f"{stem}-caption.txt").write_text("caption", encoding="utf-8")
    box = tmp / "box" / folder.name
    box.mkdir(parents=True)
    for f in folder.iterdir():
        shutil.copy2(f, box / f.name)
    send(folder)
    left = sorted(f.name for f in box.iterdir())
    assert "video-receipt-chiefs-bills.mp4" in left and "video-receipt-chiefs-bills-caption.txt" in left
    assert not any(n.startswith(("video-receipt.", "video-receipt-caption")) for n in left), left
    held = sorted(f.name for f in (tmp / "box" / "HELD - do not post" / folder.name).iterdir())
    assert "video-receipt.mp4" in held and "video-receipt-caption.txt" in held
    assert not any("chiefs" in h for h in held), held
    del os.environ["PRIORLINE_OUTBOX"]


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("usage: post_outbox.py <post folder> [more folders]")
    for arg in sys.argv[1:]:
        send(arg)
