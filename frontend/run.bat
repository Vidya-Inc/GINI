@echo off
cd /d "%~dp0"
echo.
echo   GINI Frontend ^> http://127.0.0.1:3000
echo   (Make sure backend is running on http://127.0.0.1:8000)
echo.
python serve.py
