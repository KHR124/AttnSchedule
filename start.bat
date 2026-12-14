@echo off
cd /d "%~dp0"

echo Installing dependencies...

call venv\Scripts\activate

pip install -r requirements.txt

if errorlevel 1 (

    echo Dependency installation failed.

    pause

    exit /b

)

echo Initializing database...

python init_db.py

echo Loading staff data...

python seed_data.py

echo Starting server...

python app.py

pause