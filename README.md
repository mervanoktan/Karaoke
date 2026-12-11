# 🎤 Karaoke Otomasyonu

YouTube linki ve şarkı sözlerinden **otomatik olarak** karaoke müziği (vokalsiz mp3) ve müzikle **senkron** söz dosyası (LRC) üreten, tarayıcıda çalışan bir karaoke uygulaması.

> **Girdi:** YouTube linki (orijinal şarkı) + sözler (düz metin)
> **Çıktı:** `Şarkı (karaoke).mp3` + `Şarkı.lrc` (satır ve kelime bazlı zamanlama)

---

## İçindekiler

1. [Problem](#1-problem)
2. [Çözüm](#2-çözüm)
3. [Nasıl Çalışır?](#3-nasıl-çalışır)
4. [Kurulum](#4-kurulum)
5. [Kullanım](#5-kullanım)
6. [Proje Yapısı](#6-proje-yapısı)
7. [Entegrasyon (API)](#7-entegrasyon-api)
8. [Kullanılan Teknolojiler](#8-kullanılan-teknolojiler)
9. [Sınırlamalar ve Bilinen Sorunlar](#9-sınırlamalar-ve-bilinen-sorunlar)
10. [Yol Haritası](#10-yol-haritası)

---

## 1. Problem

Canlı karaoke için şimdiye kadarki süreç şöyleydi:

1. Şarkının karaoke versiyonu YouTube'dan bulunup bir dönüştürücü sitesiyle mp3'e çevriliyordu.
2. Sözler bir yapay zeka sohbet aracına verilip "LRC dosyası oluştur" deniyordu.

**Sonuç: sözler müzikle senkron olmuyordu.** Bunun sebebi, sohbet tabanlı yapay zekanın şarkıyı **dinlememesi**: elinde sadece metin olduğu için zaman damgalarını tahmin eder. Ayrıca YouTube'daki karaoke versiyonları çoğu zaman orijinalden farklı bir kayıttır (farklı intro, tempo, ton), bu da kaymayı artırır.

## 2. Çözüm

Bu proje problemi **zorunlu hizalama (forced alignment)** ile çözer: elimizde hem ses hem de doğru sözler olduğu için, bir konuşma tanıma modeli ses dosyasını gerçekten dinleyip her kelimenin **hangi saniyede söylendiğini** bulur.

Temel fikirler:

- **Karaoke müziği orijinalden üretilir.** Ayrı bir karaoke videosu aranmaz. Yapay zeka (Demucs) orijinal şarkıyı *vokal* ve *müzik* olarak ikiye ayırır. Sözler vokal kanalına hizalanır, müzik kanalı karaoke müziği olur. İkisi aynı dosyadan çıktığı için **kayma imkânsızdır**.
- **Ekranda her zaman kullanıcının sözleri görünür.** Model şarkıyı yanlış duysa bile (örn. "nemi mi" → "nebini") sadece *zamanlamada* kullanılır, metin olarak kullanıcının girdiği sözler gösterilir.
- **Tek tıkla kullanım.** Masaüstü simgesi → link ve sözleri yapıştır → *Oluştur*. Terminal gerekmez.

## 3. Nasıl Çalışır?

```mermaid
flowchart LR
    A[YouTube linki] --> B[1. İndirme<br/>yt-dlp + ffmpeg]
    B --> C[2. Vokal ayırma<br/>Demucs htdemucs]
    C -->|vokal.wav| E[4. Hizalama<br/>Whisper + eşleştirme]
    C -->|müzik| G[karaoke.mp3]
    S[Sözler] --> D[3. Söz temizleme]
    D --> E
    E --> F[şarkı.lrc]
    F --> H[Oynatıcı arayüzü]
    G --> H
```

### Adım 1 — İndirme
`yt-dlp` ile videonun sesi indirilir ve `ffmpeg` ile WAV formatına çevrilir. Linkteki playlist/radyo parametreleri yok sayılır, yalnızca o video indirilir.

### Adım 2 — Vokal ayırma
Meta'nın **Demucs (htdemucs)** modeli şarkıyı iki kanala ayırır:
- `vokal.wav` → hizalama için kullanılır (müzik olmadığı için model sesi çok daha net duyar)
- `karaoke.mp3` → karaokede çalınacak müzik (320 kbps)

### Adım 3 — Söz temizleme
İnternetten kopyalanan sözlerdeki yaygın sorunlar otomatik düzeltilir:
- `[Nakarat]`, `(Verse 1)` gibi tek başına duran etiket satırları silinir
- `... x2`, `(x2)`, `(2x)` gibi tekrar ifadeleri satırın tekrarına açılır
- Boş satırlar atılır

### Adım 4 — Hizalama (hibrit yöntem)

İlk denemede doğrudan "metni sese oturt" yöntemi (stable-ts `align`) kullanıldı. Ancak uzun enstrümantal intro ve aralarda model kayboluyor, satırları yanlış yerlere yığıyordu (örn. 34 saniyelik introya rağmen ilk satırı 9. saniyeye koyuyordu). Bu yüzden **hibrit bir yöntem** geliştirildi:

1. **Dinle:** Whisper (`medium`) vokal kanalını yazıya döker ve her kelimenin gerçek başlangıç/bitiş zamanını verir. Yazım hatalı olabilir ama **zamanlar doğrudur**.
2. **Eşleştir:** Kullanıcının söz kelimeleri ile duyulan kelimeler **Needleman-Wunsch** (dizi hizalama) algoritmasıyla sıralı olarak eşleştirilir. Kelime benzerliği `difflib` oranıyla ölçülür (Türkçe karakterlere duyarlı normalizasyonla). Sıra korunduğu için tekrar eden nakaratlar karışmaz. İntrodaki gürültü veya fazladan duyulan kelimeler ucuz maliyetle atlanır.
3. **Doldur:** Eşleşmeyen kelimelerin zamanı aynı satırdaki komşu kelimelerden doldurulur. Hiç eşleşmeyen satırlar varsa yalnızca o zaman aralığında dar bir `stable-ts align` çalıştırılır. Son çare olarak aralık eşit bölünür.
4. **Kontrol:** Eşleşme güveni düşük (< %50) satırlar kullanıcıya *"kontrol etmeniz önerilen satırlar"* olarak raporlanır.

### Adım 5 — LRC çıktısı
Kelime bazlı **Enhanced LRC** formatı üretilir:

```
[00:33.84]<00:33.84>Kelime1 <00:36.54>kelime2 <00:37.60>kelime3 <00:41.14>
[02:37.19]
```

- `[mm:ss.xx]` satırın başlangıcı, `<mm:ss.xx>` her kelimenin başlangıcı
- Uzun enstrümantal aralarda boş satır eklenir (ekran temizlensin diye)
- Standart LRC okuyucular kelime etiketlerini yok sayıp satır bazlı gösterebilir

### Oynatıcı
Tarayıcıda çalışan oynatıcı (`arayuz/index.html`):
- Sözler müzikle birlikte kayar, aktif satır **kelime kelime renklenir**
- Enstrümantal aralarda ekran sönükleşir, bölüm başlamadan önce **3'lü geri sayım** çıkar
- **Rehber vokal:** Orijinal vokal istenirse kısık sesle arkadan verilebilir (Web Audio API ile müzikle birebir senkron)
- **Söz kaydırma:** Gerekirse ±0.1 sn ince ayar (her şarkı için hatırlanır)
- Bir satıra tıklayınca şarkı o satıra atlar
- Klavye: `Boşluk` oynat/duraklat, `← →` 5 sn atla, `[ ]` söz kaydır, `F` tam ekran

### Düzeltme ekranı
Otomasyonun hatalı bıraktığı satırlar, şarkıyı yeniden üretmeden oynatıcıdan düzeltilebilir (**✏️ Düzenle**):
- **Yazı düzeltme:** Satıra tıklanır, metin kutusunda düzeltilir. Kelime sayısı değişirse satır süresi kelimelere eşit dağıtılır.
- **Zaman kaydırma:** `−0.1s / +0.1s` ile satır kaydırılır. *"Sonraki satırları da kaydır"* işaretlenirse sonraki tüm satırlar birlikte kayar.
- **Dokunarak senkronlama:** Şarkı çalarken satır söylenmeye başladığı an `T` tuşuna (veya *⏱ Şu an başlat*) basılır. Satır o ana taşınır ve sıradaki satır seçilir, böylece art arda işaretlenebilir.
- **Kaydet / Geri al:** Kaydedilene kadar dosya değişmez. Otomasyonun ürettiği ilk hal ilk kayıtta `.lrc.yedek` olarak saklanır.

## 4. Kurulum

### Gereksinimler
| | Minimum | Önerilen |
|---|---|---|
| İşletim sistemi | Windows 10/11 | |
| Python | 3.10 – 3.12 | 3.11 |
| Ekran kartı | Gerekmez (CPU ile çalışır, 3–5 kat yavaş) | NVIDIA, 4 GB+ VRAM |
| Disk | ~6 GB (kütüphaneler + modeller) | |
| Diğer | ffmpeg, internet bağlantısı | |

### Otomatik kurulum (önerilen)
1. Projeyi indirin: `git clone <repo-linki>` veya GitHub'dan **Code → Download ZIP**
2. Klasördeki **`kurulum.bat`** dosyasına çift tıklayın

Script sırasıyla şunları yapar: Python ve ffmpeg kontrolü (ffmpeg yoksa `winget` ile kurar) → sanal ortam (`.venv`) → ekran kartına uygun PyTorch (NVIDIA varsa CUDA, yoksa CPU) → kütüphaneler → masaüstüne **Karaoke** kısayolu.

### Elle kurulum
```bash
python -m venv .venv
.venv\Scripts\activate

# NVIDIA ekran kartı varsa:
pip install torch==2.5.1 torchaudio==2.5.1 --index-url https://download.pytorch.org/whl/cu121
# Yoksa:
pip install torch==2.5.1 torchaudio==2.5.1 --index-url https://download.pytorch.org/whl/cpu

pip install -r requirements.txt
```

> İlk şarkı işlenirken Demucs ve Whisper modelleri otomatik indirilir (~1.5 GB). Bu yalnızca bir kez olur.

## 5. Kullanım

### Arayüz ile (önerilen)
1. Masaüstündeki 🎤 **Karaoke** simgesine çift tıklayın (veya `python sunucu.py`). Tarayıcıda `http://localhost:8000` açılır.
2. **＋ Yeni Şarkı** → YouTube linkini ve sözleri yapıştırın → **Oluştur**
3. İlerleme çubuğunu takip edin (şarkı başına ~1–2 dk, RTX 3050 ile)
4. Bitince **▶ Çal**

Birden fazla şarkı art arda gönderilebilir, sırayla işlenir. Uygulamayı kapatmak için paneldeki **⏻ Uygulamayı kapat** butonu kullanılır.

**İpuçları:**
- Linkin **orijinal (vokalli)** şarkıya ait olması gerekir, karaoke versiyonuna değil. Resmi klip veya "official audio" en iyi sonucu verir. Canlı performanslardan ve remix'lerden kaçının.
- Sözlerde nakarat sadece "Nakarat" diye kısaltılmışsa, o yere nakaratın sözlerini yazın.
- Sözler şarkıda söylenenle ne kadar uyumluysa sonuç o kadar iyi olur.

### Komut satırı ile
```bash
.venv\Scripts\python.exe karaoke.py "https://www.youtube.com/watch?v=..." sozler.txt --kelime
```

| Parametre | Varsayılan | Açıklama |
|---|---|---|
| `kaynak` | — | YouTube linki **veya** yerel ses dosyası (mp3, wav…) |
| `sozler` | — | Sözlerin bulunduğu UTF-8 `.txt` dosyası |
| `--kelime` | kapalı | Kelime bazlı (enhanced) LRC üretir |
| `--model` | `medium` | Whisper modeli: `small` (hızlı) / `medium` / `large-v3` (en doğru, 6 GB+ VRAM) |
| `--dil` | `tr` | Şarkının dili (`en`, `de`…) |
| `--erken` | `0.0` | Satırları kaç saniye erken göstereceği |
| `--bosluk` | `4.0` | Bu kadar saniyelik sessizlikte ekranı temizler |
| `--cikti` | `cikti/` | Çıktı klasörü |
| `--ara-dosyalari-tut` | kapalı | Ayrılmış vokal dosyasını da saklar (rehber vokal için gerekli) |

Çıktılar `cikti/<Sanatçı - Şarkı>/` klasörüne yazılır.

### Google Colab ile (kurulumsuz, ücretsiz GPU)
[![Colab'da aç](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/mervanoktan/Karaoke/blob/main/karaoke_colab.ipynb)

Bilgisayarda kurulum yapmadan veya ekran kartı belleği yetmediğinde [`karaoke_colab.ipynb`](karaoke_colab.ipynb) defteri kullanılabilir. Colab'ın ücretsiz **T4 GPU**'sunda (16 GB) çalışır, kodu bu depodan çeker.

1. Yukarıdaki butonla açın → **Çalışma zamanı → Çalışma zamanı türünü değiştir → T4 GPU** (TPU değil; Demucs ve Whisper NVIDIA/CUDA için yazılmıştır)
2. Hücreleri sırayla çalıştırın: kurulum → link/mp3 → sözler → oluştur → indir
3. İnen zip'teki klasörü `cikti/` içine kopyalayınca şarkı masaüstü uygulamasında görünür

> Colab, Google sunucularında çalıştığı için YouTube indirmeleri bazen engellenir. Bu durumda defterdeki **mp3_yukle** seçeneğiyle şarkı bilgisayardan yüklenir.

## 6. Proje Yapısı

```
karaoke_otomasyon/
├── karaoke.py          # Ana işlem hattı: indirme → ayırma → hizalama → LRC
├── sunucu.py           # Yerel web sunucusu + iş kuyruğu + API
├── arayuz/
│   ├── index.html      # Oynatıcı ve "Yeni Şarkı" paneli (tek dosya, bağımlılıksız)
│   ├── karaoke.ico     # Masaüstü simgesi
│   └── karaoke.png
├── kurulum.bat         # Tek tıkla kurulum + masaüstü kısayolu
├── karaoke_colab.ipynb # Google Colab (ücretsiz GPU) defteri
├── requirements.txt
└── cikti/              # Üretilen şarkılar (git'e eklenmez)
```

## 7. Entegrasyon (API)

`sunucu.py` basit bir HTTP API sunar. Başka bir sistem (PHP, Node.js, .NET vb.) bu uç noktalara istek atarak otomasyonu kullanabilir.

| Metot | Uç nokta | Açıklama |
|---|---|---|
| `POST` | `/api/olustur` | Yeni şarkı işi başlatır. Gövde: `{"link": "...", "sozler": "..."}` → iş bilgisi (`id`) döner |
| `GET` | `/api/isler` | Tüm işlerin durumu: `durum` (`sirada` / `calisiyor` / `bitti` / `hata`), `adim` (0–4), `ad`, `uyarilar`, `hata` |
| `GET` | `/api/sarkilar` | Hazır şarkılar ve dosya adresleri (`lrc`, `karaoke`, `vokal`) |
| `POST` | `/api/kaydet` | Düzeltilmiş LRC'yi kaydeder. Gövde: `{"ad": "Sanatçı - Şarkı", "lrc": "..."}` |
| `POST` | `/api/kapat` | Sunucuyu kapatır |

Örnek:
```bash
curl -X POST http://localhost:8000/api/olustur -H "Content-Type: application/json" -d "{\"link\":\"https://www.youtube.com/watch?v=...\",\"sozler\":\"1. satır\n2. satır\"}"
```

> Şu an sunucu yalnızca `127.0.0.1` üzerinden erişilebilir (yerel kullanım). Başka bir makineden kullanmak için bkz. [Yol Haritası](#10-yol-haritası).

## 8. Kullanılan Teknolojiler

| Kütüphane | Görevi | Lisans |
|---|---|---|
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | YouTube'dan ses indirme | Unlicense |
| [FFmpeg](https://ffmpeg.org/) | Ses formatı dönüştürme | LGPL/GPL |
| [Demucs](https://github.com/adefossez/demucs) (Meta) | Vokal / müzik ayırma (htdemucs modeli) | MIT |
| [OpenAI Whisper](https://github.com/openai/whisper) | Konuşma tanıma (yazıya dökme) | MIT |
| [stable-ts](https://github.com/jianfch/stable-ts) | Whisper için kararlı kelime zamanlaması ve hizalama | MIT |
| [PyTorch](https://pytorch.org/) | Yapay zeka modellerinin çalıştırılması (CUDA) | BSD |
| Python standart kütüphanesi | Web sunucusu (`http.server`), eşleştirme (`difflib`) | PSF |
| Web Audio API | Tarayıcıda senkron çift kanallı çalma | — |

## 9. Sınırlamalar ve Bilinen Sorunlar

- **Söz uyumsuzluğu:** İnternetteki sözler şarkıda söylenenden farklıysa (eksik/fazla tekrar, farklı sıra) zamanlar doğru kalır, ancak ilgili satırların *yazısı* yanlış olabilir. Bu satırlar kontrol listesinde raporlanır ve düzeltme ekranından düzeltilebilir.
- **Tek kelimelik / çok kısa satırlar** eşleştirmede zorlanabilir ve kontrol listesine düşebilir.
- **Vokal ayırma kusursuz değildir:** Bazı şarkılarda müzikte hafif vokal izi kalabilir. Geri vokaller de silinir.
- **Hızlı rap, yoğun efektli vokaller, canlı kayıtlar** daha düşük doğrulukla hizalanır.
- Şimdiye kadar sınırlı sayıda Türkçe şarkıyla test edilmiştir.

> **Telif notu:** Bu araç kişisel ve özel kullanım (arkadaş arası eğlence) amacıyla geliştirilmiştir. Üretilen ses ve söz dosyaları telifli içerik barındırdığı için depoya eklenmez (`.gitignore`). YouTube içeriklerinin indirilmesi YouTube Kullanım Koşulları'na tabidir.

## 10. Yol Haritası

- [x] **Düzeltme ekranı:** Oynatırken hatalı satıra tıklayıp yazısını düzeltme ve zamanını kaydırma
- [ ] Yerel ses dosyası yükleme (arayüzden mp3 sürükle-bırak)
- [ ] Hazır (profesyonel) karaoke kaydı kullanma seçeneği: iki ses arasındaki kaymanın otomatik hesaplanması
- [ ] Ana platforma entegrasyon: ağ üzerinden erişim, kimlik doğrulama, Docker paketi
- [ ] Daha fazla şarkıyla doğruluk testi ve parametre ayarı
