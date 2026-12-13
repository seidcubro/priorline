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


KINDS = {"called": "Prediction Receipt", "receipt": "Prediction Receipt", "miss": "Review",
         "best": "Upcoming Projections", "stat": "Statistical Insight", "versus": "Statistical Insight",
         "compare": "Statistical Insight", "model": "Statistical Insight", "weekly": "Weekly Recap",
         "lesson": "Product", "product": "Product"}
ORDER = ["Prediction Receipt", "Weekly Recap", "Statistical Insight", "Product", "Upcoming Projections",
         "Upcoming Projection", "Review"]
WHEN = {"Prediction Receipt": "the morning, while the game is still being talked about",
        "Weekly Recap": "the morning", "Statistical Insight": "midday", "Product": "midday",
        "Upcoming Projections": "the afternoon before the games", "Review": "when it suits",
        "Upcoming Projection": "two to four hours before its kickoff"}


def slot(box: Path, folder: Path, make=True) -> Path:
    """Where one post folder lives in the outbox: a folder for its day, and in
    it a numbered folder of its own, named for what kind of post it is. The
    number is the order it arrived in and never changes once given."""
    name = folder.name
    day = name[:10] if len(name) > 10 and name[4] == "-" and name[:4].isdigit() else ""
    words = name[11:].split("-") if day else name.split("-")
    words = [w for w in words if w not in ("auto", "reel") and not (w[:1] == "q" and w[1:].isdigit())]
    kind = next((KINDS[w] for w in words if w in KINDS), "Upcoming Projection")
    about = " ".join(w for w in words if w not in KINDS).title()
    label = f"{kind}{' - ' + about if about else ''}"
    home = box / (day or "undated")
    have = [d for d in home.iterdir() if d.is_dir() and d.name[:2].isdigit()] if home.is_dir() else []
    for d in have:
        if d.name[5:] == label:
            return d
    out = home / f"{len(have) + 1:02d} - {label}"
    if make:
        out.mkdir(parents=True, exist_ok=True)
    return out


def named(folder: Path) -> dict:
    """What each file is called in the outbox. A folder with one video gets
    video.mp4, instagram-caption.txt and x-caption.txt; with more than one,
    each keeps its own name in front."""
    videos = sorted(f.stem for f in folder.glob("*.mp4") if not f.stem.endswith("-draft"))
    out = {}
    for stem in videos:
        front = "" if len(videos) == 1 else stem + "-"
        out[f"{stem}.mp4"] = f"{front}video.mp4" if front == "" else f"{stem}.mp4"
        out[f"{stem}-caption.txt"] = f"{front}instagram-caption.txt"
        out[f"{stem}-x-caption.txt"] = f"{front}x-caption.txt"
    return out


def hold(mp4, why: str) -> int:
    """Take a video that is already in the outbox back out of it, into a
    folder called HELD beside it, with a note saying why. Nothing is deleted."""
    box = where()
    mp4 = Path(mp4)
    if box is None:
        return 0
    src = slot(box, mp4.parent, make=False)
    held = box / "HELD - do not post" / mp4.parent.name
    names, n = named(mp4.parent), 0
    # Its own files and nothing else. Matching on how the name starts
    # took video-receipt-chiefs-bills out with video-receipt.
    for name in belongs(mp4):
        for f in (src / names.get(name, name), box / mp4.parent.name / name):
            if f.is_file():
                held.mkdir(parents=True, exist_ok=True)
                shutil.move(str(f), str(held / name))
                n += 1
    if n:
        (held / (mp4.stem + "-WHY.txt")).write_text(why + "\n", encoding="utf-8")
    return n


def brief(home: Path) -> None:
    """DAILY-BRIEF.md for one day's folder: what is there, in the order to
    post it, why each was made, and anything to look at first. Written again
    every time something lands. It reads files and never fails a delivery."""
    try:
        posts = sorted((d for d in home.iterdir() if d.is_dir()),
                       key=lambda d: (next((i for i, k in enumerate(ORDER) if d.name[5:].startswith(k)), 9), d.name))
        lines = [f"# PriorLine, {home.name}", "",
                 f"{len(posts)} post(s) ready. Posting is by hand. Suggested order:", ""]
        for n, d in enumerate(posts, 1):
            kind = next((k for k in sorted(WHEN, key=len, reverse=True) if d.name[5:].startswith(k)), "")
            cap = d / "instagram-caption.txt"
            first = cap.read_text(encoding="utf-8").strip().splitlines()[0] if cap.exists() else ""
            why = (d / "why.txt").read_text(encoding="utf-8").strip() if (d / "why.txt").exists() else "made by hand"
            has = ", ".join(sorted(f.name for f in d.iterdir() if f.name != "why.txt"))
            lines += [f"## {n}. {d.name}", "", f"- Post: {WHEN.get(kind, 'when it suits')}",
                      f"- Opens: {first}" if first else "- No Instagram caption in this folder",
                      f"- Why this one: {why}", f"- In the folder: {has}", ""]
        held = home.parent / "HELD - do not post"
        mine = [d.name for d in held.iterdir() if d.name.startswith(home.name)] if held.is_dir() else []
        lines += ["## To look at first", ""]
        lines += [f"- Held back and not to be posted: {m} (the reason is in its folder)" for m in mine] or ["- Nothing held back."]
        need = home.parent / "MARKETING NEEDS YOU.txt"
        if need.exists():
            lines.append("- " + need.read_text(encoding="utf-8").strip().replace("\n\n", "\n- "))
        try:
            import marketing_intel as intel
            import marketing_research as research
            con = research.db()
            lines += ["", "## Money and experiments", "",
                      f"- Voice on this machine today: ${research.spent(con, 'voice'):.2f}; this month: "
                      f"${research.spent(con, 'voice', month=True):.2f}"]
            for e in intel.db().execute("SELECT variable, arms FROM experiments WHERE status = 'open'"):
                lines.append(f"- Being tried: {e['variable']} ({e['arms']})")
        except Exception:   # noqa: BLE001
            pass
        (home / "DAILY-BRIEF.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        pass


def send(folder) -> int:
    """Copy a post folder's finished files into the outbox: the day's folder,
    then a numbered folder of its own."""
    folder = Path(folder)
    if os.environ.get("PRIORLINE_NO_OUTBOX"):   # marketing_daybefore.py lays its own posts out
        return 0
    box = where()
    if box is None:
        print("  no outbox folder set, so nothing was copied to the phone "
              "(see scripts/post_outbox.py)")
        return 0
    try:
        out = slot(box, folder)
        names, n = named(folder), 0
        # A video whose words are not fit to post takes its caption with it.
        held = {f.stem: unfit(f) for f in folder.glob("*.mp4")}
        held = {k: v for k, v in held.items() if v}
        for stem_, why in held.items():
            print(f"  held back: {stem_}.mp4 ({why})")
            hold(folder / f"{stem_}.mp4", why)
        for f in sorted(folder.iterdir()):
            if any(f.name in belongs(folder / f"{k}.mp4") for k in held) or f.stem.endswith("-draft"):
                continue
            # The words to read over a video are for building it, not posting it.
            # The captions written for each video are for posting and do go.
            script = (f.suffix == ".txt" and f.stem.startswith("video-")
                      and not f.stem.endswith("-caption"))
            if f.is_file() and f.suffix in SEND and f.name not in SKIP and not script:
                target = out / names.get(f.name, f.name)
                if (not target.exists() or target.stat().st_size != f.stat().st_size
                        or target.stat().st_mtime < f.stat().st_mtime):
                    shutil.copy2(f, target)
                    n += 1
        brief(out.parent)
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
    box = slot(tmp / "box", folder)
    assert box.parent.name == "2026-11-26" and box.name == "01 - Prediction Receipt", box
    for f in folder.iterdir():
        shutil.copy2(f, box / named(folder).get(f.name, f.name))
    send(folder)
    assert slot(tmp / "box", folder) == box and (box.parent / "DAILY-BRIEF.md").exists()
    left = sorted(f.name for f in box.iterdir())
    assert "video-receipt-chiefs-bills.mp4" in left and "video-receipt-chiefs-bills-instagram-caption.txt" in left
    assert not any(n.startswith(("video-receipt.", "video-receipt-instagram")) for n in left), left
    held = sorted(f.name for f in (tmp / "box" / "HELD - do not post" / folder.name).iterdir())
    assert "video-receipt.mp4" in held and "video-receipt-caption.txt" in held
    assert not any("chiefs" in h for h in held), held
    one = tmp / "2026-12-10-auto-q3-sam-darnold"
    one.mkdir()
    for name in ("video-reel-sam-darnold.mp4", "video-reel-sam-darnold-caption.txt",
                 "video-reel-sam-darnold-x-caption.txt", "video-reel-sam-darnold.txt", "why.txt"):
        (one / name).write_text("Sam Darnold, under.", encoding="utf-8")
    send(one)
    got = sorted(f.name for f in (tmp / "box" / "2026-12-10" / "01 - Upcoming Projection - Sam Darnold").iterdir())
    assert got == ["instagram-caption.txt", "video.mp4", "why.txt", "x-caption.txt"], got
    assert "Sam Darnold, under." in (tmp / "box" / "2026-12-10" / "DAILY-BRIEF.md").read_text(encoding="utf-8")
    del os.environ["PRIORLINE_OUTBOX"]


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("usage: post_outbox.py <post folder> [more folders]")
    for arg in sys.argv[1:]:
        send(arg)
