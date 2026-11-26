@echo off
rem Starts the e-waste web app. Keep this window open while people use the site; close it to stop.
cd /d "%~dp0"
python -m streamlit run app.py
pause
