@echo off
echo Iniciando LMS Course Downloader...
cd /d "%~dp0backend"
pip install -r requirements.txt -q
if exist adaptadores_locales\requirements.txt pip install -r adaptadores_locales\requirements.txt -q
echo.
echo Backend corriendo en http://localhost:8000
echo Abre http://localhost:8000 en tu navegador.
echo Presiona Ctrl+C para detener.
echo.
start "" http://localhost:8000
python -m uvicorn main:app --host 127.0.0.1 --port 8000 --reload
pause
