@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Instalando Renzo Portfolio Manager...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo ERROR: No se pudieron instalar las dependencias.
  pause
  exit /b 1
)

echo @echo off> "%USERPROFILE%\Desktop\Renzo Portfolio Manager.bat"
echo cd /d "%%~dp0">> "%USERPROFILE%\Desktop\Renzo Portfolio Manager.bat"
echo cd /d "%~dp0">> "%USERPROFILE%\Desktop\Renzo Portfolio Manager.bat"
echo python -m streamlit run app\dashboard.py>> "%USERPROFILE%\Desktop\Renzo Portfolio Manager.bat"

echo.
echo Instalacion terminada.
echo Se creo el acceso "Renzo Portfolio Manager.bat" en el escritorio.
echo Abre config.json y valida la ruta de tu Excel antes del primer uso.
pause
