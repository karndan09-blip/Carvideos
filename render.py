import asyncio
import json
import os
import pathlib
import re
import subprocess
import urllib.parse
import urllib.request

import edge_tts

VOICE = os.environ.get("VOICE", "hi-IN-SwaraNeural")
scenes = json.loads(os.environ["SCENES"])

work = pathlib.Path("work")
out = pathlib.Path("out")
work.mkdir(exist_ok=True)
out.mkdir(exist_ok=True)
UA = {"User-Agent": "car-video-bot/1.0 (GitHub Actions)"}


def run(cmd):
    subprocess.run(cmd, check=True)


def fetch(url):
    req = urllib.request.Request(url, headers=UA)
    return urllib.request.urlopen(req, timeout=60).read()


def commons_search(query, dest):
    params = {
        "action": "query",
        "generator": "search",
        "gsrsearch": query + " filetype:bitmap",
        "gsrnamespace": "6",
        "gsrlimit": "8",
        "prop": "imageinfo",
        "iiprop": "url|mime|extmetadata",
        "iiurlwidth": "1920",
        "format": "json",
    }
    data = json.loads(fetch("https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode(params)))
    pages = sorted(data.get("query", {}).get("pages", {}).values(), key=lambda p: p.get("index", 0))
    for p in pages:
        ii = p.get("imageinfo", [{}])[0]
        if ii.get("mime") in ("image/jpeg", "image/png"):
            dest.write_bytes(fetch(ii.get("thumburl") or ii["url"]))
            meta = ii.get("extmetadata", {})
            artist = re.sub("<[^>]+>", "", meta.get("Artist", {}).get("value", "unknown"))
            lic = meta.get("LicenseShortName", {}).get("value", "")
            return f'{p["title"]} | {artist} | {lic} | {ii.get("descriptionurl", "")}'
    return None


def get_image(query, dest):
    words = query.split()
    for q in (query, " ".join(words[:3]), " ".join(words[:2])):
        try:
            credit = commons_search(q, dest)
            if credit:
                return credit
        except Exception as e:
            print("image search failed:", q, e)
    return None


async def tts(text, dest):
    for attempt in range(3):
        try:
            await edge_tts.Communicate(text, VOICE, rate="-5%").save(str(dest))
            return
        except Exception as e:
            print("tts retry", attempt, e)
            await asyncio.sleep(3)
    raise RuntimeError("Edge TTS failed after 3 attempts")


def duration(path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, check=True)
    return float(r.stdout.strip())


def srt_time(t):
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def split_sentences(text):
    parts = [p.strip() for p in re.split(r"(?<=[\u0964!?.])\s+", text) if p.strip()]
    return parts or [text]


run(["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x101820:s=1920x1080", "-frames:v", "1", str(work / "fallback.png")])

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
srt_lines, credits, clips = [], ["Images from Wikimedia Commons (see each license):"], []
clock, idx = 0.0, 1

for i, sc in enumerate(scenes, 1):
    img = work / f"img{i}.jpg"
    credit = get_image(sc["img"], img)
    if credit:
        credits.append(f"Scene {i}: {credit}")
    else:
        img = work / "fallback.png"
        credits.append(f"Scene {i}: no image found, used plain background")

    audio = work / f"voice{i}.mp3"
    asyncio.run(tts(sc["say"], audio))
    dur = duration(audio)

    (work / f"title{i}.txt").write_text(sc["title"], encoding="utf-8")
    vf = (
        "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,setsar=1,"
        f"drawtext=fontfile={FONT}:textfile={work}/title{i}.txt:expansion=none:fontsize=64:"
        "fontcolor=white:borderw=3:bordercolor=black:box=1:boxcolor=black@0.45:boxborderw=18:"
        "x=(w-text_w)/2:y=50,format=yuv420p"
    )
    clip = work / f"clip{i}.mp4"
    run([
        "ffmpeg", "-y", "-loop", "1", "-i", str(img), "-i", str(audio), "-vf", vf, "-r", "30",
        "-c:v", "libx264", "-tune", "stillimage", "-preset", "veryfast",
        "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2", "-shortest", str(clip),
    ])
    clips.append(clip)

    sents = split_sentences(sc["say"])
    total_chars = sum(len(s) for s in sents)
    t = clock
    for s in sents:
        d = dur * len(s) / total_chars
        srt_lines += [str(idx), f"{srt_time(t)} --> {srt_time(t + d)}", s, ""]
        idx += 1
        t += d
    clock += dur

(work / "subs.srt").write_text("\n".join(srt_lines), encoding="utf-8")
(work / "list.txt").write_text("".join(f"file '{c.name}'\n" for c in clips), encoding="utf-8")
run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(work / "list.txt"), "-c", "copy", str(work / "joined.mp4")])

style = "FontName=Noto Sans Devanagari,FontSize=13,Outline=2,Shadow=0,MarginV=45,Alignment=2"
run([
    "ffmpeg", "-y", "-i", str(work / "joined.mp4"),
    "-vf", f"subtitles={work}/subs.srt:force_style='{style}'",
    "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-c:a", "copy", str(out / "car_video.mp4"),
])
(out / "credits.txt").write_text("\n".join(credits), encoding="utf-8")
print(f"Done. Total length {clock / 60:.1f} minutes")
