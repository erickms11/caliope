import os
import sys
import json
import re
import time
import shutil
import subprocess
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
SONGS_DIR = BASE_DIR / "songs"
SONGS_DIR.mkdir(exist_ok=True)
TEMP_SONGS_DIR = SONGS_DIR / "temp"
TEMP_SONGS_DIR.mkdir(exist_ok=True)

YOUTUBE_URL_RE = re.compile(
    r'^https?://(?:www\.|m\.|music\.)?(?:youtube\.com/(?:watch\?[^\s]*v=|shorts/|live/)|youtu\.be/)[a-zA-Z0-9_-]{11}(?:[&?][^\s]*)?$'
)


def get_yt_dlp_cmd():
    """Retorna o comando base do yt-dlp compatível com PC (bin/yt-dlp) e Termux/ARM (pip/system)."""
    sys_bin = shutil.which("yt-dlp")
    if sys_bin:
        return [sys_bin]
    local_bin = BASE_DIR / "bin" / "yt-dlp"
    # Verifica se não é Termux/ARM incompatível com o binário x86_64 local
    if local_bin.exists() and not os.environ.get("TERMUX_VERSION"):
        return [str(local_bin)]
    return [sys.executable, "-m", "yt_dlp"]

def run_cmd(cmd, check=True):
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if check and res.returncode != 0:
        raise RuntimeError(f"Command failed ({res.returncode}): {' '.join(cmd)}\n{res.stderr}")
    return res

def clean_karaoke_title(raw_title, raw_artist=""):
    """
    Remove tags de canais de Karaokê do YouTube e extrai Título e Artista limpos
    Ex: 'Ponto do Karaokê 2 Dois Amores, Duas Paixões' -> ('Dois Amores, Duas Paixões', 'Calcinha Preta')
        'Bruno & Marrone - Bijuteria (Karaokê Oficial)' -> ('Bijuteria', 'Bruno & Marrone')
        'It Will Rain by Bruno Mars - Karaoke with BACKING VOCALS' -> ('It Will Rain', 'Bruno Mars')
    """
    clean = raw_title
    channel_tags = [
        r'ponto\s*do\s*karaok[eê](\s*\d+)?',
        r'sing\s*king(\s*karaoke)?',
        r'karafun(\s*karaoke)?',
        r'muramatsu(\s*karaok[eê])?',
        r'vagalume(\s*karaok[eê])?',
        r'karaok[eê]\s*brasil',
        r'kbkaraoke',
    ]
    for tag in channel_tags:
        clean = re.sub(tag, '', clean, flags=re.IGNORECASE)

    clean = re.sub(r'\(.*?\)', '', clean)
    clean = re.sub(r'\[.*?\]', '', clean)
    clean = re.sub(r'\|.*$', '', clean)

    phrases = [
        r'karaoke\s+with\s+backing\s+vocals?',
        r'with\s+backing\s+vocals?',
        r'backing\s+vocals?',
        r'vocal\s+guide',
        r'guide\s+melody',
        r'vers[aã]o\s+karaok[eê]',
        r'karaoke\s+version',
        r'com\s+letra',
        r'with\s+lyrics',
        r'karaok[eê]',
        r'karaoke',
        r'playback',
        r'instrumental',
        r'remastered',
        r'oficial',
        r'official',
        r'hd',
        r'4k',
        r'hq'
    ]
    for p in phrases:
        clean = re.sub(rf'\b{p}\b', '', clean, flags=re.IGNORECASE)

    clean = re.sub(r'\s+', ' ', clean).strip(' -_–|')

    artist = ""
    title = clean

    # Check for "Song by Artist"
    if re.search(r'\s+by\s+', clean, flags=re.IGNORECASE):
        parts = re.split(r'\s+by\s+', clean, flags=re.IGNORECASE, maxsplit=1)
        title = parts[0].strip(' -_–|')
        artist = parts[1].strip(' -_–|')
    elif " - " in clean or " – " in clean:
        delimiter = " - " if " - " in clean else " – "
        parts = clean.split(delimiter, 1)
        p0 = parts[0].strip(' -_–|')
        p1 = parts[1].strip(' -_–|')
        # Heurística: se raw_artist corresponder a p1, o formato original era "Música - Artista"
        if raw_artist and (raw_artist.lower() in p1.lower()) and (raw_artist.lower() not in p0.lower()):
            title = p0
            artist = p1
        else:
            artist = p0
            title = p1

    title = title.strip(' "\'“”–-')
    artist = artist.strip(' "\'“”–-')
    if not artist and raw_artist:
        artist = raw_artist.strip(' "\'“”–-')

    return title, artist

def process_youtube_song(youtube_url, progress_callback=None, ephemeral=False):
    """
    Pipeline Videokê YouTube:
    Baixa o vídeo de karaokê (com áudio instrumental de estúdio e letra original no vídeo),
    otimizado para execução instantânea no navegador e pontuação em tempo real pelo microfone.
    """
    if not YOUTUBE_URL_RE.match(youtube_url or ""):
        raise ValueError("URL inválida. Envie um link válido de vídeo do YouTube.")

    def report(step, pct, msg):
        print(f"[{pct}%] {msg}")
        if progress_callback:
            progress_callback(step, pct, msg)

    yt_cmd = get_yt_dlp_cmd()
    report("downloading", 15, "Obtendo dados do vídeo de Karaokê...")

    cmd_info = yt_cmd + [
        "--dump-json",
        "--no-playlist",
        "--extractor-args", "youtube:player_client=android,web",
        youtube_url
    ]
    info_res = run_cmd(cmd_info)
    info = json.loads(info_res.stdout)

    video_id = info.get("id")
    raw_title = info.get("title", "Karaokê")
    raw_artist = info.get("artist") or info.get("uploader") or info.get("channel", "")
    duration = info.get("duration", 180)
    if duration and duration > 900:
        raise ValueError("Vídeo muito longo (máximo 15 minutos).")
    thumbnail = info.get("thumbnail")

    title, artist = clean_karaoke_title(raw_title, raw_artist)
    safe_folder = re.sub(r'[^a-zA-Z0-9_\-]', '_', f"{artist}_{title}")[:45] + f"_{video_id[:6]}"
    target_root = TEMP_SONGS_DIR if ephemeral else SONGS_DIR
    rel_prefix = f"songs/temp/{safe_folder}" if ephemeral else f"songs/{safe_folder}"
    song_dir = target_root / safe_folder
    song_dir.mkdir(parents=True, exist_ok=True)

    video_file = song_dir / "video.mp4"

    max_h = "480" if os.environ.get("CALIOPE_LOW_MEM") == "1" else "720"
    fmt = f"bestvideo[height<={max_h}][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<={max_h}]+bestaudio/best[height<={max_h}]/best[height<=480]/18/best"

    report("downloading", 45, f"Baixando vídeo leve com letra de: {title}...")
    cmd_dl = yt_cmd + [
        "--extractor-args", "youtube:player_client=android,web",
        "-f", fmt,
        "--merge-output-format", "mp4",
        "-o", str(video_file),
        "--no-playlist",
        youtube_url
    ]
    run_cmd(cmd_dl)

    # Salvar thumbnail local em WebP otimizado (rápido e leve)
    local_thumb_rel = f"{rel_prefix}/thumbnail.webp"
    thumb_saved = False
    temp_thumb = song_dir / "temp_thumb.tmp"

    if thumbnail and str(thumbnail).startswith("http"):
        try:
            req = urllib.request.Request(thumbnail, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                if resp.status == 200:
                    with open(temp_thumb, "wb") as f_out:
                        f_out.write(resp.read())
            cmd_conv = [
                "ffmpeg", "-y", "-i", str(temp_thumb),
                "-vf", "scale=480:-1", "-q:v", "78",
                str(song_dir / "thumbnail.webp")
            ]
            run_cmd(cmd_conv, check=False)
            if (song_dir / "thumbnail.webp").exists() and (song_dir / "thumbnail.webp").stat().st_size > 500:
                thumb_saved = True
        except Exception:
            pass
        finally:
            if temp_thumb.exists():
                temp_thumb.unlink()

    # Fallback: se não salvou via URL, extrai frame do próprio vídeo baixado
    if not thumb_saved and video_file.exists():
        try:
            cmd_extract = [
                "ffmpeg", "-y", "-ss", "00:00:05", "-i", str(video_file),
                "-vframes", "1", "-vf", "scale=480:-1", "-q:v", "78",
                str(song_dir / "thumbnail.webp")
            ]
            run_cmd(cmd_extract, check=False)
            if (song_dir / "thumbnail.webp").exists() and (song_dir / "thumbnail.webp").stat().st_size > 500:
                thumb_saved = True
        except Exception:
            pass

    final_thumb = local_thumb_rel if thumb_saved else (thumbnail or "")

    # Detecção automática de categoria (Nacional vs Internacional)
    common_en = {'the', 'you', 'love', 'me', 'my', 'and', 'for', 'to', 'in', 'of', 'it', 'on', 'with', 'all', 'like', 'feat', 'ft'}
    words = set(re.findall(r'[a-zA-Z]+', f"{title} {artist}".lower()))
    is_international = len(words.intersection(common_en)) >= 2
    category = "internacional" if is_international else "nacional"

    report("finalizing", 85, "Registrando no catálogo do Videokê...")
    song_data = {
        "id": safe_folder,
        "title": title,
        "artist": artist if artist else "Karaokê",
        "genre": "Videokê Oficial",
        "category": category,
        "difficulty": "Dinâmica",
        "bpm": 120,
        "duration": round(duration, 1),
        "thumbnail": final_thumb,
        "videoUrl": f"{rel_prefix}/video.mp4",
        "audioUrl": f"{rel_prefix}/video.mp4",
        "hasVideoLyrics": True,
        "ephemeral": ephemeral,
        "createdAt": round(time.time(), 1),
        "notes": []
    }

    with open(song_dir / "song.json", "w", encoding="utf-8") as f:
        json.dump(song_data, f, ensure_ascii=False, indent=2)

    report("done", 100, f"🎉 {title} pronta para cantar no Videokê!")
    return song_data


def _parse_view_count(text):
    """Converte strings como '2,3 mi de visualizações', '845 mil', '1.2M', '12.345' para inteiro."""
    if not text:
        return 0
    s = text.lower().strip()
    m = re.search(r'([\d.,]+)\s*(bi|b|mi|m|mil|k)?', s)
    if not m:
        return 0
    num_str = m.group(1)
    unit = m.group(2) or ''
    if unit in ('bi', 'b', 'mi', 'm'):
        num_str = num_str.replace('.', '').replace(',', '.')
        try:
            mult = 1_000_000_000 if unit in ('bi', 'b') else 1_000_000
            return int(float(num_str) * mult)
        except ValueError:
            return 0
    elif unit in ('mil', 'k'):
        num_str = num_str.replace('.', '').replace(',', '.')
        try:
            return int(float(num_str) * 1_000)
        except ValueError:
            return 0
    else:
        digits = re.sub(r'[^\d]', '', num_str)
        return int(digits) if digits else 0


def _parse_duration_seconds(text):
    """Converte '3:45' ou '1:02:10' para segundos."""
    if not text or ':' not in text:
        return 0
    parts = [p for p in text.strip().split(':') if p.isdigit()]
    if not parts:
        return 0
    total = 0
    for p in parts:
        total = total * 60 + int(p)
    return total


def _iter_video_renderers(node):
    """Percorre recursivamente o JSON do InnerTube coletando videoRenderer."""
    if isinstance(node, dict):
        if 'videoRenderer' in node and isinstance(node['videoRenderer'], dict):
            yield node['videoRenderer']
        for v in node.values():
            yield from _iter_video_renderers(v)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_video_renderers(item)


def search_youtube_karaoke(query, limit=8):
    """
    Busca vídeos de karaokê no YouTube via InnerTube (sem API key),
    garante 'karaoke' na consulta e ordena por visualizações.
    """
    q = (query or '').strip()
    if not q:
        return []

    if not re.search(r'\bkaraok[eê]\b', q, flags=re.IGNORECASE):
        q = f"{q} karaoke"

    payload = {
        "context": {
            "client": {
                "clientName": "WEB",
                "clientVersion": "2.20241120.01.00",
                "hl": "pt",
                "gl": "BR"
            }
        },
        "query": q
    }
    req = urllib.request.Request(
        "https://www.youtube.com/youtubei/v1/search",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"}
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    seen_ids = set()
    results = []

    for vr in _iter_video_renderers(data):
        vid = vr.get('videoId')
        if not vid or vid in seen_ids:
            continue
        seen_ids.add(vid)

        title_runs = vr.get('title', {}).get('runs', [])
        title = ''.join(r.get('text', '') for r in title_runs).strip()
        if not title:
            continue

        length_text = vr.get('lengthText', {}).get('simpleText', '')
        dur_sec = _parse_duration_seconds(length_text)
        # Ignora lives (sem duração) ou vídeos maiores que 15 minutos
        if dur_sec <= 0 or dur_sec > 900:
            continue

        view_text = vr.get('viewCountText', {}).get('simpleText', '') or vr.get('shortViewCountText', {}).get('simpleText', '')
        views = _parse_view_count(view_text)

        owner_runs = vr.get('ownerText', {}).get('runs', [])
        channel = owner_runs[0].get('text', '') if owner_runs else ''

        thumbs = vr.get('thumbnail', {}).get('thumbnails', [])
        thumb = thumbs[-1].get('url', '') if thumbs else f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"

        has_karaoke = bool(re.search(r'karaok[eê]|playback|instrumental|letra', title, flags=re.IGNORECASE))

        results.append({
            "videoId": vid,
            "url": f"https://www.youtube.com/watch?v={vid}",
            "title": title,
            "channel": channel,
            "durationText": length_text,
            "duration": dur_sec,
            "views": views,
            "viewsText": view_text or "",
            "thumbnail": thumb,
            "hasKaraokeTag": has_karaoke
        })

    # Ordena priorizando vídeos que realmente têm karaokê/playback no título e maior nº de visualizações
    results.sort(key=lambda r: (1 if r['hasKaraokeTag'] else 0, r['views']), reverse=True)
    return results[:limit]


if __name__ == "__main__":
    if len(sys.argv) > 1:
        process_youtube_song(sys.argv[1])
    else:
        print("Uso: python3 processor.py <YOUTUBE_URL>")
