# -*- coding: utf-8 -*-
"""
core.py - logique réseau de LanTransfert (sans interface graphique).
Même protocole que la version PC : un téléphone et un PC peuvent échanger des fichiers.
"""
import http.client
import io
import json
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    from PIL import Image, ImageOps
    HAS_PIL = True
    RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS
except Exception:
    HAS_PIL = False

ANDROID = "ANDROID_ARGUMENT" in os.environ

HTTP_PORT = 8765
DISCOVERY_PORT = 8766
CHUNK = 1024 * 1024
SOCK_BUF = 4 * 1024 * 1024
THUMB_W, THUMB_H = 320, 180

VIDEO_EXT = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".mpg", ".mpeg", ".3gp", ".ts"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff"}

shared_files = {}      # id -> chemin
meta = {}              # id -> {"thumb": bytes|None, "duration": str|None}
shared_lock = threading.Lock()
_next_id = 1


# ------------------------------------------------------------------ utilitaires
def human_size(n):
    for unit in ("o", "Ko", "Mo", "Go", "To"):
        if n < 1024 or unit == "To":
            return f"{n:.0f} {unit}" if unit == "o" else f"{n:.1f} {unit}"
        n /= 1024


def format_duration(sec):
    sec = int(sec)
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def unique_path(folder, name):
    base, ext = os.path.splitext(name)
    path = os.path.join(folder, name)
    i = 1
    while os.path.exists(path):
        path = os.path.join(folder, f"{base} ({i}){ext}")
        i += 1
    return path


def get_local_ips():
    """Toutes les adresses IPv4 locales utiles (Wi-Fi, point d'accès, Ethernet...)."""
    ips = []
    if ANDROID:
        try:
            from jnius import autoclass
            NI = autoclass("java.net.NetworkInterface")
            en = NI.getNetworkInterfaces()
            while en.hasMoreElements():
                addrs = en.nextElement().getInetAddresses()
                while addrs.hasMoreElements():
                    a = addrs.nextElement()
                    host = a.getHostAddress()
                    if (not a.isLoopbackAddress()) and ":" not in host and a.isSiteLocalAddress():
                        ips.append(host)
        except Exception:
            pass
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        ips.append(s.getsockname()[0])
    except Exception:
        pass
    finally:
        s.close()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.append(info[4][0])
    except Exception:
        pass
    out = []
    for ip in ips:
        if not ip.startswith("127.") and ip not in out:
            out.append(ip)
    return out or ["127.0.0.1"]


# ------------------------------------------------------------------ miniatures
def _finish_thumb(img):
    img = ImageOps.fit(img.convert("RGB"), (THUMB_W, THUMB_H), RESAMPLE)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return buf.getvalue()


def android_video_frame(path):
    """Image JPEG + durée d'une vidéo, via MediaMetadataRetriever (Android)."""
    from jnius import autoclass
    MMR = autoclass("android.media.MediaMetadataRetriever")
    Bitmap = autoclass("android.graphics.Bitmap")
    BAOS = autoclass("java.io.ByteArrayOutputStream")
    CF = autoclass("android.graphics.Bitmap$CompressFormat")
    r = MMR()
    duration, data = None, None
    try:
        r.setDataSource(path)
        d = r.extractMetadata(9)            # METADATA_KEY_DURATION (ms)
        dur_ms = int(d) if d else 0
        if dur_ms:
            duration = format_duration(dur_ms / 1000)
        bmp = r.getFrameAtTime(int(dur_ms * 1000 * 0.1), 2)   # OPTION_CLOSEST_SYNC
        if bmp is not None:
            w, h = bmp.getWidth(), bmp.getHeight()
            tw = THUMB_W
            th = max(1, int(h * tw / max(w, 1)))
            small = Bitmap.createScaledBitmap(bmp, tw, th, True)
            bos = BAOS()
            small.compress(CF.JPEG, 80, bos)
            data = bytes(bytearray([b & 0xFF for b in bos.toByteArray()]))
    finally:
        r.release()
    return data, duration


def ffmpeg_video_frame(path):
    """Image JPEG + durée d'une vidéo via ffmpeg/ffprobe (ordinateur, pour les tests)."""
    exe = shutil.which("ffmpeg")
    if not exe:
        return None, None
    duration = None
    probe = shutil.which("ffprobe")
    if probe:
        try:
            out = subprocess.run([probe, "-v", "error", "-show_entries", "format=duration",
                                  "-of", "csv=p=0", path], capture_output=True, timeout=20).stdout
            duration = format_duration(float(out.decode().strip()))
        except Exception:
            pass
    for ss in ("3", "0"):
        try:
            out = subprocess.run([exe, "-v", "error", "-ss", ss, "-i", path, "-frames:v", "1",
                                  "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
                                 capture_output=True, timeout=30).stdout
            if out:
                return out, duration
        except Exception:
            pass
    return None, duration


def make_thumb(path):
    """(octets JPEG ou None, durée ou None)"""
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in IMAGE_EXT:
            if not HAS_PIL:
                return None, None
            img = Image.open(path)
            try:
                img.draft("RGB", (THUMB_W * 2, THUMB_H * 2))
            except Exception:
                pass
            return _finish_thumb(ImageOps.exif_transpose(img)), None
        if ext in VIDEO_EXT:
            raw, dur = android_video_frame(path) if ANDROID else ffmpeg_video_frame(path)
            if raw and HAS_PIL:
                raw = _finish_thumb(Image.open(io.BytesIO(raw)))
            return raw, dur
    except Exception:
        pass
    return None, None


def _meta_worker(fid, path, on_meta):
    jpeg, duration = make_thumb(path)
    with shared_lock:
        if fid in shared_files:
            meta[fid] = {"thumb": jpeg, "duration": duration}
    if on_meta:
        on_meta(fid)


# ------------------------------------------------------------------ fichiers partagés
def add_shared(path, on_meta=None):
    """Ajoute un fichier au partage. Retourne l'élément (dict) ou None si déjà présent."""
    global _next_id
    with shared_lock:
        if path in shared_files.values():
            return None
        fid = _next_id
        _next_id += 1
        shared_files[fid] = path
    name, size = os.path.basename(path), os.path.getsize(path)
    item = {"id": fid, "name": name, "size": size, "duration": None, "thumb": False,
            "key": f"{fid}:{name}:{size}", "path": path}
    threading.Thread(target=_meta_worker, args=(fid, path, on_meta), daemon=True).start()
    return item


def remove_shared(ids):
    with shared_lock:
        for i in ids:
            shared_files.pop(i, None)
            meta.pop(i, None)


def get_meta(fid):
    with shared_lock:
        return dict(meta.get(fid) or {})


# ------------------------------------------------------------------ serveur HTTP
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        try:
            self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, SOCK_BUF)
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass

    def _send_bytes(self, data, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _id(self):
        try:
            return int(self.path.split("/")[2])
        except (ValueError, IndexError):
            return None

    def do_GET(self):
        try:
            if self.path == "/list":
                with shared_lock:
                    items = []
                    for fid, path in shared_files.items():
                        if os.path.isfile(path):
                            m = meta.get(fid) or {}
                            items.append({"id": fid, "name": os.path.basename(path),
                                          "size": os.path.getsize(path),
                                          "duration": m.get("duration"),
                                          "thumb": bool(m.get("thumb"))})
                self._send_bytes(json.dumps(items).encode("utf-8"), "application/json")
            elif self.path.startswith("/thumb/"):
                fid = self._id()
                with shared_lock:
                    data = (meta.get(fid) or {}).get("thumb")
                if fid is None or not data:
                    self.send_error(404)
                    return
                self._send_bytes(data, "image/jpeg")
            elif self.path.startswith("/file/"):
                fid = self._id()
                with shared_lock:
                    path = shared_files.get(fid)
                if fid is None or not path or not os.path.isfile(path):
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(os.path.getsize(path)))
                quoted = urllib.parse.quote(os.path.basename(path))
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quoted}")
                self.end_headers()
                self.wfile.flush()
                with open(path, "rb") as f:
                    self.connection.sendfile(f)
            else:
                self.send_error(404)
        except OSError:
            pass   # l'autre appareil a annulé / coupé


def start_http_server():
    server = ThreadingHTTPServer(("0.0.0.0", HTTP_PORT), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# ------------------------------------------------------------------ découverte automatique
class Discovery:
    def __init__(self):
        self.my_ips = get_local_ips()
        self.peer_ip = None
        self.peer_seen = 0
        threading.Thread(target=self._broadcast, daemon=True).start()
        threading.Thread(target=self._listen, daemon=True).start()

    def _broadcast(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        msg = f"LANTRANSFERT:{HTTP_PORT}".encode()
        while True:
            self.my_ips = get_local_ips()    # le réseau peut changer (point d'accès activé...)
            targets = {"255.255.255.255"}
            for ip in self.my_ips:
                p = ip.split(".")
                if len(p) == 4:
                    targets.add(".".join(p[:3] + ["255"]))
            for t in targets:
                try:
                    s.sendto(msg, (t, DISCOVERY_PORT))
                except Exception:
                    pass
            time.sleep(2)

    def _listen(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("", DISCOVERY_PORT))
        except OSError:
            return
        while True:
            try:
                data, addr = s.recvfrom(1024)
            except Exception:
                continue
            if data.startswith(b"LANTRANSFERT:") and addr[0] not in self.my_ips:
                self.peer_ip = addr[0]
                self.peer_seen = time.time()


# ------------------------------------------------------------------ client
def fetch_json(ip, path, timeout=2):
    with urllib.request.urlopen(f"http://{ip}:{HTTP_PORT}{path}", timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch_bytes(ip, path, timeout=8):
    with urllib.request.urlopen(f"http://{ip}:{HTTP_PORT}{path}", timeout=timeout) as r:
        return r.read()


class Downloader:
    """Un téléchargement annulable."""

    def __init__(self):
        self.cancel_event = threading.Event()
        self.sock = None

    def cancel(self):
        self.cancel_event.set()
        s = self.sock
        if s is not None:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass

    def run(self, ip, item, dest_path, progress_cb=None):
        """Retourne 'done' ou 'cancelled'. Lève une exception en cas d'erreur."""
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.sock = sock
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, SOCK_BUF)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(15)
            sock.connect((ip, HTTP_PORT))
            conn = http.client.HTTPConnection(ip, HTTP_PORT, timeout=15)
            conn.sock = sock
            conn.request("GET", f"/file/{item['id']}")
            resp = conn.getresponse()
            if resp.status != 200:
                raise RuntimeError(f"Le serveur a répondu {resp.status}")
            total = int(resp.headers.get("Content-Length", item["size"]) or 1)
            buf = bytearray(CHUNK)
            view = memoryview(buf)
            got, start, last = 0, time.time(), 0
            with open(dest_path, "wb", buffering=0) as out:
                while True:
                    if self.cancel_event.is_set():
                        break
                    n = resp.readinto(buf)
                    if not n:
                        break
                    out.write(view[:n])
                    got += n
                    now = time.time()
                    if progress_cb and now - last > 0.2:
                        last = now
                        progress_cb(got, total, got / max(now - start, 0.001))
            if self.cancel_event.is_set():
                self._rm(dest_path)
                return "cancelled"
            if got < total:
                raise RuntimeError("Transfert interrompu avant la fin.")
            return "done"
        except Exception:
            self._rm(dest_path)
            if self.cancel_event.is_set():
                return "cancelled"
            raise
        finally:
            self.sock = None
            try:
                if sock:
                    sock.close()
            except OSError:
                pass

    @staticmethod
    def _rm(path):
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass
