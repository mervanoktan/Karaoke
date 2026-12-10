@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ============================================
echo   Karaoke Otomasyonu - Kurulum
echo ============================================
echo.

REM ---- 1. Python
python --version >nul 2>&1
if errorlevel 1 (
    echo [HATA] Python bulunamadi. https://www.python.org/downloads/ adresinden
    echo        Python 3.10 - 3.12 kurun ve "Add Python to PATH" kutusunu isaretleyin.
    pause & exit /b 1
)

REM ---- 2. ffmpeg
where ffmpeg >nul 2>&1
if errorlevel 1 (
    echo ffmpeg bulunamadi, winget ile kuruluyor...
    winget install -e --id Gyan.FFmpeg --accept-source-agreements --accept-package-agreements
    echo.
    echo [!] ffmpeg kuruldu. Bu pencereyi kapatip kurulum.bat'i TEKRAR calistirin.
    pause & exit /b 0
)

REM ---- 3. Sanal ortam
if not exist ".venv\Scripts\python.exe" (
    echo Sanal ortam olusturuluyor...
    python -m venv .venv || (echo [HATA] venv olusturulamadi & pause & exit /b 1)
)
set PY=.venv\Scripts\python.exe
%PY% -m pip install --upgrade pip -q

REM ---- 4. PyTorch (NVIDIA varsa CUDA, yoksa CPU surumu)
nvidia-smi >nul 2>&1
if errorlevel 1 (
    echo NVIDIA ekran karti bulunamadi - CPU surumu kuruluyor (islem daha yavas olur^)...
    set TORCH_URL=https://download.pytorch.org/whl/cpu
) else (
    echo NVIDIA ekran karti bulundu - CUDA surumu kuruluyor (~2.5 GB^)...
    set TORCH_URL=https://download.pytorch.org/whl/cu121
)
%PY% -m pip install torch==2.5.1 torchaudio==2.5.1 --index-url %TORCH_URL% || (echo [HATA] PyTorch kurulamadi & pause & exit /b 1)

REM ---- 5. Diger kutuphaneler
echo Kutuphaneler kuruluyor...
%PY% -m pip install -r requirements.txt || (echo [HATA] Kutuphaneler kurulamadi & pause & exit /b 1)

REM ---- 6. Masaustu kisayolu
echo Masaustu kisayolu olusturuluyor...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$p=(Get-Location).Path; $s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Karaoke.lnk');" ^
  "$s.TargetPath=$p+'\.venv\Scripts\pythonw.exe'; $s.Arguments='\"'+$p+'\sunucu.py\"'; $s.WorkingDirectory=$p;" ^
  "$s.IconLocation=$p+'\arayuz\karaoke.ico,0'; $s.Description='Karaoke uygulamasini acar'; $s.Save()"

echo.
echo ============================================
echo   Kurulum tamamlandi!
echo   Masaustundeki "Karaoke" simgesine cift tiklayin.
echo   (Ilk sarkida modeller indirilir, ~1.5 GB)
echo ============================================
pause
