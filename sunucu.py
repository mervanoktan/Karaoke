"""
Karaoke uygulama sunucusu.

    python sunucu.py          -> http://localhost:8000 adresinde uygulamayı açar

- cikti/ klasöründeki şarkıları (karaoke mp3 + lrc [+ vokal wav]) listeler
- Arayüzden gelen "link + sözler" isteklerini sıraya alıp karaoke.py ile işler
  (ekran kartı tek iş kaldırabildiği için aynı anda bir şarkı işlenir)
"""

import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent
CIKTI = ROOT / "cikti"
PORT = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8000
ADRES = f"http://localhost:{PORT}"

# Arka planda pencere açılmasın (masaüstü kısayolundan pythonw ile açıldığında)
PENCERESIZ = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


# ---------------------------------------------------------------- şarkı listesi

def url(p: Path | None) -> str | None:
    return "/" + quote(p.relative_to(ROOT).as_posix()) if p else None


def sarkilari_listele() -> list[dict]:
    sarkilar = []
    if not CIKTI.exists():
        return sarkilar
    klasorler = [k for k in CIKTI.iterdir() if k.is_dir() and not k.name.startswith("_")]
    for klasor in sorted(klasorler, key=lambda k: k.stat().st_mtime, reverse=True):
        # Colab zip'i Windows'ta "Tümünü ayıkla" ile açılınca klasör iç içe oluyor
        ic = klasor / klasor.name
        if not any(klasor.glob("*.lrc")) and ic.is_dir():
            klasor = ic
        lrc = next(klasor.glob("*.lrc"), None)
        karaoke = next(klasor.glob("*(karaoke).mp3"), None)
        if not (lrc and karaoke):
            continue
        sarkilar.append({
            "ad": klasor.name,
            "lrc": url(lrc),
            "karaoke": url(karaoke),
            "vokal": url(next(klasor.glob("*(vokal).*"), None)),
        })
    return sarkilar


# ---------------------------------------------------------------- iş kuyruğu

isler: dict[str, dict] = {}
kuyruk: "queue.Queue[str]" = queue.Queue()
kilit = threading.Lock()


def is_ekle(link: str, sozler: str) -> dict:
    is_ = {
        "id": uuid.uuid4().hex[:8],
        "link": link,
        "sozler": sozler,
        "durum": "sirada",      # sirada | calisiyor | bitti | hata
        "adim": 0,              # 0..4
        "mesaj": "Sırada bekliyor",
        "ad": None,
        "uyarilar": [],
        "hata": None,
        "zaman": time.time(),
    }
    with kilit:
        isler[is_["id"]] = is_
    kuyruk.put(is_["id"])
    return is_


def is_calistir(is_: dict):
    with tempfile.NamedTemporaryFile("w", suffix=".txt", encoding="utf-8", delete=False) as f:
        f.write(is_["sozler"])
        soz_dosyasi = f.name

    ortam = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    komut = [sys.executable.replace("pythonw.exe", "python.exe"), str(ROOT / "karaoke.py"),
             is_["link"], soz_dosyasi, "--kelime", "--ara-dosyalari-tut"]
    is_.update(durum="calisiyor", mesaj="Başlatılıyor…")
    son_satirlar: list[str] = []
    uyari_modu = False
    try:
        p = subprocess.Popen(komut, cwd=ROOT, env=ortam, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             encoding="utf-8", errors="replace", creationflags=PENCERESIZ)
        for satir in p.stdout:
            satir = satir.rstrip()
            if not satir:
                continue
            son_satirlar = (son_satirlar + [satir])[-15:]
            m = re.match(r"^(\d)/4 (.*)", satir)
            if m:
                is_.update(adim=int(m.group(1)) - 1, mesaj=m.group(2).rstrip("."))
            elif satir.startswith("Bitti -> "):
                is_["ad"] = Path(satir[len("Bitti -> "):].strip()).name
            elif satir.startswith("Kontrol etmeniz"):
                uyari_modu = True
            elif uyari_modu and satir.startswith("   "):
                is_["uyarilar"].append(satir.strip())
        p.wait()
        if p.returncode == 0 and is_["ad"]:
            is_.update(durum="bitti", adim=4, mesaj="Hazır")
        else:
            hatalar = [s for s in son_satirlar if "Error" in s or "rror:" in s]
            is_.update(durum="hata", mesaj="Hata oluştu", hata=(hatalar or son_satirlar or ["Bilinmeyen hata"])[-1])
    except Exception as e:  # noqa: BLE001
        is_.update(durum="hata", mesaj="Hata oluştu", hata=str(e))
    finally:
        Path(soz_dosyasi).unlink(missing_ok=True)


def isci():
    while True:
        is_id = kuyruk.get()
        is_calistir(isler[is_id])


# ---------------------------------------------------------------- HTTP

class Isleyici(SimpleHTTPRequestHandler):
    def json_gonder(self, veri, kod=200):
        govde = json.dumps(veri, ensure_ascii=False).encode("utf-8")
        self.send_response(kod)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(govde)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(govde)

    def do_GET(self):
        if self.path == "/":
            self.path = "/arayuz/index.html"
        if self.path == "/api/sarkilar":
            return self.json_gonder(sarkilari_listele())
        if self.path == "/api/isler":
            with kilit:
                liste = sorted(isler.values(), key=lambda i: i["zaman"], reverse=True)
                return self.json_gonder([{k: v for k, v in i.items() if k != "sozler"} for i in liste])
        return super().do_GET()

    def do_POST(self):
        uzunluk = int(self.headers.get("Content-Length") or 0)
        try:
            veri = json.loads(self.rfile.read(uzunluk) or b"{}")
        except json.JSONDecodeError:
            return self.json_gonder({"hata": "Geçersiz istek"}, 400)

        if self.path == "/api/olustur":
            link = (veri.get("link") or "").strip()
            sozler = (veri.get("sozler") or "").strip()
            if not re.match(r"^https?://(www\.|m\.|music\.)?(youtube\.com|youtu\.be)/", link):
                return self.json_gonder({"hata": "Geçerli bir YouTube linki girin."}, 400)
            if len(sozler.splitlines()) < 2:
                return self.json_gonder({"hata": "Sözleri yapıştırın (en az birkaç satır)."}, 400)
            return self.json_gonder(is_ekle(link, sozler))

        if self.path == "/api/kaydet":
            klasor = (CIKTI / str(veri.get("ad") or "")).resolve()
            lrc_metni = veri.get("lrc") or ""
            if klasor.parent != CIKTI.resolve() or not klasor.is_dir():
                return self.json_gonder({"hata": "Şarkı bulunamadı"}, 404)
            lrc = next(klasor.glob("*.lrc"), None) or next((klasor / klasor.name).glob("*.lrc"), None)
            if not lrc or "[" not in lrc_metni:
                return self.json_gonder({"hata": "Geçersiz LRC"}, 400)
            yedek = lrc.with_suffix(".lrc.yedek")
            if not yedek.exists():  # otomasyonun ürettiği ilk hal korunur
                yedek.write_bytes(lrc.read_bytes())
            lrc.write_text(lrc_metni, encoding="utf-8")
            return self.json_gonder({"tamam": True})

        if self.path == "/api/kapat":
            self.json_gonder({"tamam": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return

        return self.json_gonder({"hata": "Bulunamadı"}, 404)

    def end_headers(self):
        # ses / lrc dosyaları yeniden üretildiğinde tarayıcı eskisini göstermesin
        if not self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def log_message(self, *args):
        pass


class Sunucu(ThreadingHTTPServer):
    # Windows'ta SO_REUSEADDR aynı porta ikinci bir kopyanın bağlanmasına izin veriyor;
    # kapatıp porta özel erişim istiyoruz ki ikinci açılış "zaten çalışıyor" diye anlaşılsın.
    allow_reuse_address = False

    def server_bind(self):
        import socket
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


if __name__ == "__main__":
    try:
        sunucu = Sunucu(("127.0.0.1", PORT), partial(Isleyici, directory=str(ROOT)))
    except OSError:
        # Zaten çalışıyor: sadece tarayıcıyı aç
        webbrowser.open(ADRES)
        sys.exit(0)

    threading.Thread(target=isci, daemon=True).start()
    print(f"Karaoke uygulaması: {ADRES}   (kapatmak için Ctrl+C)")
    if "--tarayici-acma" not in sys.argv:
        webbrowser.open(ADRES)
    try:
        sunucu.serve_forever()
    except KeyboardInterrupt:
        pass
