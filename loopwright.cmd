@echo off
rem SPDX-License-Identifier: MIT
if defined VIRTUAL_ENV goto venv
if exist "%SystemRoot%\py.exe" goto launcher
python -B -X utf8 "%~dp0.agents\skills\loopwright\scripts\rt.py" %*
exit /b %errorlevel%
:launcher
"%SystemRoot%\py.exe" -3 -B -X utf8 "%~dp0.agents\skills\loopwright\scripts\rt.py" %*
exit /b %errorlevel%
:venv
"%VIRTUAL_ENV%\Scripts\python.exe" -B -X utf8 "%~dp0.agents\skills\loopwright\scripts\rt.py" %*
exit /b %errorlevel%
