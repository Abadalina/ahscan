@echo off
chcp 65001 >nul
rem Doble clic: pasa los escaneos de AHScan a historico.csv (en esta carpeta)
rem y, si el juego esta cerrado, vacia los escaneos del archivo del juego.
python "%~dp0ahscan_export.py" --limpiar
echo.
pause
