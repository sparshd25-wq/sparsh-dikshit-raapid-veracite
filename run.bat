@echo off
setlocal
cd /d "%~dp0"
if errorlevel 1 (
  echo ERROR: Could not change to the Veracite project folder.
  pause
  exit /b 1
)

set "PYTHON=%CD%\.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
  echo ERROR: The project virtual environment is missing.
  echo Create it with: py -3.11 -m venv .venv
  echo Then install dependencies with: .venv\Scripts\python.exe -m pip install -r requirements.lock
  pause
  exit /b 1
)

echo Checking the project Python environment...
"%PYTHON%" -c "import fastapi, uvicorn, pydantic, dotenv, rank_bm25, sklearn, numpy, google.genai, openai, rich, yaml, markdown, httpx; import veracite.api"
if errorlevel 1 (
  echo ERROR: One or more Veracite dependencies are missing or the app cannot import.
  echo Repair the environment with: .venv\Scripts\python.exe -m pip install -r requirements.lock
  pause
  exit /b 1
)
"%PYTHON%" -m pip check
if errorlevel 1 (
  echo ERROR: Installed packages have dependency conflicts. Review the output above.
  pause
  exit /b 1
)

echo.
echo Veracite is starting at http://localhost:8000
echo Open that URL in your browser. Keep this window open; press Ctrl+C to stop the server.
"%PYTHON%" -m uvicorn veracite.api:app --host 127.0.0.1 --port 8000
if errorlevel 1 echo ERROR: Veracite stopped with an error. Check the server output above.
pause
