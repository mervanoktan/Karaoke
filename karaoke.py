"""
Karaoke otomasyonu: YouTube linki (veya ses dosyası) + sözler  ->  karaoke.mp3 + senkron .lrc

Kullanım:
    python karaoke.py "https://www.youtube.com/watch?v=..." sozler.txt
    python karaoke.py sarki.mp3 sozler.txt --kelime      (kelime bazlı enhanced LRC)

Adımlar:
    1. yt-dlp ile sesi indir (yerel dosya verilirse atlanır)
    2. Demucs ile vokal / enstrümantal ayır
    3. Sözleri temizle ([Nakarat] etiketleri, "x2" tekrarları)
    4. stable-ts ile sözleri vokal kanalına hizala
    5. .lrc ve karaoke.mp3 yaz
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")


# ---------------------------------------------------------------- 1. indirme

def indir(kaynak: str, klasor: Path) -> tuple[Path, str]:
    """URL ise indirir, yerel dosya ise kopyalar. (wav yolu, başlık) döner."""
    if Path(kaynak).exists():
        hedef = klasor / "orijinal.wav"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", kaynak, hedef], check=True)
        return hedef, Path(kaynak).stem

    import yt_dlp

    ayarlar = {
        "format": "bestaudio/best",
        "outtmpl": str(klasor / "orijinal.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "noprogress": True,
        "no_warnings": True,
        "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "wav"}],
    }
    with yt_dlp.YoutubeDL(ayarlar) as ydl:
        bilgi = ydl.extract_info(kaynak, download=True)
    return klasor / "orijinal.wav", bilgi.get("title", "sarki")


# ---------------------------------------------------------------- 2. ayırma

def vokal_ayir(wav: Path, klasor: Path) -> tuple[Path, Path]:
    """Demucs htdemucs ile (vokal, enstrümantal) wav yollarını döner."""
    subprocess.run(
        [sys.executable, "-m", "demucs", "--two-stems=vocals", "-n", "htdemucs",
         "--segment", "7", "-o", str(klasor / "demucs"), str(wav)],
        check=True,
    )
    cikti = klasor / "demucs" / "htdemucs" / wav.stem
    return cikti / "vocals.wav", cikti / "no_vocals.wav"


# ---------------------------------------------------------------- 3. söz temizleme

TEKRAR = re.compile(r"[\(\[]?\s*[xX×]\s*(\d)\s*[\)\]]?\s*$|[\(\[]\s*(\d)\s*[xX×]\s*[\)\]]\s*$")
ETIKET = re.compile(r"^\s*[\[\(].*[\]\)]\s*$")  # [Nakarat], (Verse 1) gibi tek başına satırlar


def sozleri_temizle(metin: str) -> list[str]:
    satirlar = []
    for satir in metin.splitlines():
        satir = satir.strip()
        if not satir or ETIKET.match(satir):
            continue
        tekrar = 1
        m = TEKRAR.search(satir)
        if m:
            tekrar = int(m.group(1) or m.group(2))
            satir = satir[: m.start()].strip()
        satirlar.extend([satir] * tekrar)
    return satirlar


# ---------------------------------------------------------------- 4. hizalama
#
# Hibrit yöntem:
#   a) Whisper vokali yazıya döker -> kelimelerin GERÇEK zamanları (yazımı hatalı olabilir)
#   b) Bizim sözlerimiz bu kelimelerle benzerliğe göre sıralı eşleştirilir (Needleman-Wunsch)
#   c) Eşleşmeyen kelimeler komşulardan doldurulur; hiç bulunamayan satırlar
#      sadece o boşlukta stable-ts align ile yerleştirilir.
# Böylece uzun intro / enstrümantal aralar hizalamayı bozmaz.

def normalize(kelime: str) -> str:
    kelime = kelime.replace("I", "ı").replace("İ", "i").lower()
    return re.sub(r"[^\wçğıöşü]", "", kelime)


def benzerlik(a: str, b: str) -> float:
    from difflib import SequenceMatcher
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def eslestir(soz: list[str], duyulan: list[str]) -> list[tuple[int | None, float]]:
    """Her söz kelimesi için (duyulan kelime indeksi | None, benzerlik) döner."""
    n, m = len(soz), len(duyulan)
    BOSLUK = -0.45
    skor = [[0.0] * (m + 1) for _ in range(n + 1)]
    yon = [[0] * (m + 1) for _ in range(n + 1)]  # 0=çapraz, 1=söz atla, 2=duyulan atla
    for i in range(1, n + 1):
        skor[i][0], yon[i][0] = i * BOSLUK, 1
    for j in range(1, m + 1):
        skor[0][j], yon[0][j] = j * BOSLUK * 0.3, 2  # duyulan fazlalık (intro gürültüsü) ucuz
    benz = [[benzerlik(soz[i], duyulan[j]) for j in range(m)] for i in range(n)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            secenekler = (
                skor[i - 1][j - 1] + (2 * benz[i - 1][j - 1] - 1),
                skor[i - 1][j] + BOSLUK,
                skor[i][j - 1] + BOSLUK * 0.3,
            )
            yon[i][j] = max(range(3), key=lambda k: secenekler[k])
            skor[i][j] = secenekler[yon[i][j]]

    sonuc: list[tuple[int | None, float]] = [(None, 0.0)] * n
    i, j = n, m
    while i > 0 and j > 0:
        if yon[i][j] == 0:
            b = benz[i - 1][j - 1]
            sonuc[i - 1] = (j - 1, b) if b >= 0.5 else (None, 0.0)
            i, j = i - 1, j - 1
        elif yon[i][j] == 1:
            i -= 1
        else:
            j -= 1
    return sonuc


def hizala(vokal: Path, satirlar: list[str], dil: str, model_adi: str) -> list[dict]:
    import stable_whisper
    import torch

    cihaz = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"   model: {model_adi} ({cihaz})")
    model = stable_whisper.load_model(model_adi, device=cihaz)

    # a) dinle
    dokum = model.transcribe(str(vokal), language=dil, verbose=None)
    duyulan = [w for s in dokum.segments for w in (s.words or []) if normalize(w.word)]

    # b) eşleştir
    soz_kelimeleri = [(si, k) for si, satir in enumerate(satirlar) for k in satir.split()]
    eslesme = eslestir([normalize(k) for _, k in soz_kelimeleri], [normalize(w.word) for w in duyulan])

    sonuc = [{"metin": s, "kelimeler": [], "guven": 0.0} for s in satirlar]
    for (si, kelime), (j, b) in zip(soz_kelimeleri, eslesme):
        w = duyulan[j] if j is not None else None
        sonuc[si]["kelimeler"].append({
            "kelime": kelime,
            "bas": w.start if w else None,
            "son": w.end if w else None,
            "b": b,
        })

    # c) boşlukları doldur
    sure = dokum.segments[-1].end if dokum.segments else 0.0
    eksik_bloklar = []
    for si, satir in enumerate(sonuc):
        kelimeler = satir["kelimeler"]
        satir["guven"] = sum(k["b"] for k in kelimeler) / len(kelimeler)
        if not any(k["bas"] is not None for k in kelimeler):
            if eksik_bloklar and eksik_bloklar[-1][-1] == si - 1:
                eksik_bloklar[-1].append(si)
            else:
                eksik_bloklar.append([si])
            continue
        satir_ici_doldur(kelimeler)

    ses = None
    for blok in eksik_bloklar:
        sol = satir_sonu(sonuc[blok[0] - 1]) if blok[0] > 0 else 0.0
        sag = satir_basi(sonuc[blok[-1] + 1]) if blok[-1] + 1 < len(sonuc) else sure + 5
        if sag - sol > 1.5:
            import whisper
            if ses is None:
                ses = whisper.load_audio(str(vokal))
            parca = ses[int(sol * 16000): int(sag * 16000)]
            metin = "\n".join(satirlar[i] for i in blok)
            r = model.align(parca, metin, language=dil, original_split=True)
            segmentler = [s for s in r.segments if s.text.strip()]
            if len(segmentler) == len(blok):
                for si, seg in zip(blok, segmentler):
                    for k, w in zip(sonuc[si]["kelimeler"], seg.words):
                        k["bas"], k["son"] = sol + w.start, sol + w.end
                continue
        # son çare: boşluğu eşit böl
        adim = (sag - sol) / len(blok)
        for n, si in enumerate(blok):
            kelimeler = sonuc[si]["kelimeler"]
            kelimeler[0]["bas"] = sol + n * adim
            kelimeler[-1]["son"] = sol + (n + 1) * adim - 0.2
            satir_ici_doldur(kelimeler)

    # satırlar geriye gitmesin
    onceki = 0.0
    for satir in sonuc:
        for k in satir["kelimeler"]:
            k["bas"] = max(k["bas"], onceki)
            k["son"] = max(k["son"], k["bas"])
            onceki = k["bas"]
    return sonuc


def satir_basi(satir: dict) -> float:
    return satir["kelimeler"][0]["bas"]


def satir_sonu(satir: dict) -> float:
    return satir["kelimeler"][-1]["son"]


def satir_ici_doldur(kelimeler: list[dict], kelime_suresi: float = 0.35):
    """Zamanı bilinmeyen kelimeleri bilinen komşuların arasına yayar."""
    bilinen = [i for i, k in enumerate(kelimeler) if k["bas"] is not None]
    if not bilinen:
        return
    ilk, son = bilinen[0], bilinen[-1]
    for i in range(ilk - 1, -1, -1):
        kelimeler[i]["son"] = kelimeler[i + 1]["bas"]
        kelimeler[i]["bas"] = kelimeler[i]["son"] - kelime_suresi
    for i in range(son + 1, len(kelimeler)):
        kelimeler[i]["bas"] = kelimeler[i - 1]["son"] if kelimeler[i - 1]["son"] is not None else kelimeler[i - 1]["bas"]
        kelimeler[i]["son"] = kelimeler[i]["bas"] + kelime_suresi
    for a, b in zip(bilinen, bilinen[1:]):
        if b - a > 1:
            t0, t1 = kelimeler[a]["son"], kelimeler[b]["bas"]
            adim = max(t1 - t0, 0) / (b - a)
            for n, i in enumerate(range(a + 1, b), start=1):
                kelimeler[i]["bas"] = t0 + (n - 1) * adim
                kelimeler[i]["son"] = t0 + n * adim
    for k in kelimeler:
        if k["son"] is None:
            k["son"] = k["bas"] + kelime_suresi


# ---------------------------------------------------------------- 5. LRC yazma

def zaman(sn: float) -> str:
    sn = max(sn, 0.0)
    dk, sn = divmod(sn, 60)
    return f"{int(dk):02d}:{sn:05.2f}"


def lrc_yaz(sonuc: list[dict], baslik: str, kelime: bool, erken: float, bosluk: float) -> tuple[str, list[str]]:
    satirlar = [f"[ti:{baslik}]", "[by:karaoke-otomasyon]", ""]
    uyarilar = []

    for i, satir in enumerate(sonuc):
        bas, son = satir_basi(satir), satir_sonu(satir)
        if kelime:
            parcalar = " ".join(f"<{zaman(k['bas'])}>{k['kelime']}" for k in satir["kelimeler"])
            satirlar.append(f"[{zaman(bas - erken)}]{parcalar} <{zaman(son)}>")
        else:
            satirlar.append(f"[{zaman(bas - erken)}]{satir['metin']}")

        if satir["guven"] < 0.5:
            uyarilar.append(f"{zaman(bas)}  {satir['metin']}")

        # Uzun enstrümantal arada ekranı temizlemek için boş satır
        sonraki = satir_basi(sonuc[i + 1]) if i + 1 < len(sonuc) else None
        if sonraki is None or sonraki - son > bosluk:
            satirlar.append(f"[{zaman(son + 0.5)}]")

    return "\n".join(satirlar) + "\n", uyarilar


# ---------------------------------------------------------------- ana akış

def guvenli_ad(ad: str) -> str:
    return re.sub(r'[<>:"/\\|?*]+', "", ad).strip()[:80] or "sarki"


def main():
    p = argparse.ArgumentParser(description="YouTube linki + sözler -> karaoke.mp3 + senkron LRC")
    p.add_argument("kaynak", help="YouTube linki veya yerel ses dosyası (orijinal, vokalli)")
    p.add_argument("sozler", help="Sözlerin bulunduğu .txt dosyası (UTF-8)")
    p.add_argument("--cikti", default=str(ROOT / "cikti"), help="Çıktı klasörü")
    p.add_argument("--dil", default="tr", help="Şarkı dili (tr, en, ...)")
    p.add_argument("--model", default="medium", help="Whisper modeli: small / medium / large-v3")
    p.add_argument("--kelime", action="store_true", help="Kelime bazlı (enhanced) LRC üret")
    p.add_argument("--erken", type=float, default=0.0, help="Satırları kaç sn erken göster")
    p.add_argument("--bosluk", type=float, default=4.0, help="Bu kadar sn sessizlikte ekranı temizle")
    p.add_argument("--ara-dosyalari-tut", action="store_true", help="Vokal wav vb. dosyaları silme")
    a = p.parse_args()

    satirlar = sozleri_temizle(Path(a.sozler).read_text(encoding="utf-8"))
    if not satirlar:
        sys.exit("Söz dosyası boş görünüyor.")

    gecici = Path(a.cikti) / "_gecici"
    gecici.mkdir(parents=True, exist_ok=True)

    print("1/4 Ses alınıyor...")
    wav, baslik = indir(a.kaynak, gecici)

    print("2/4 Vokal ayrılıyor (Demucs)...")
    vokal, enstrumantal = vokal_ayir(wav, gecici)

    print(f"3/4 Sözler hizalanıyor ({len(satirlar)} satır)...")
    sonuc = hizala(vokal, satirlar, a.dil, a.model)

    print("4/4 Dosyalar yazılıyor...")
    ad = guvenli_ad(baslik)
    hedef = Path(a.cikti) / ad
    hedef.mkdir(parents=True, exist_ok=True)

    lrc, uyarilar = lrc_yaz(sonuc, baslik, a.kelime, a.erken, a.bosluk)
    (hedef / f"{ad}.lrc").write_text(lrc, encoding="utf-8")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(enstrumantal),
                    "-b:a", "320k", str(hedef / f"{ad} (karaoke).mp3")], check=True)
    if a.ara_dosyalari_tut:
        shutil.copy(vokal, hedef / f"{ad} (vokal).wav")
    shutil.rmtree(gecici, ignore_errors=True)

    print(f"\nBitti -> {hedef}")
    if uyarilar:
        print("\nKontrol etmeniz önerilen satırlar (hizalama güveni düşük):")
        for u in uyarilar:
            print("  ", u)


if __name__ == "__main__":
    main()
