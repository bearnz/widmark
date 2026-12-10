@echo off
rem The phone app: build it with Briefcase and put it on an Android phone over USB.
rem   android dev           run it in a window on this PC
rem   android run [-d ID]   build, install and start it on the phone, then follow its log
rem   android apk           build the debug APK only
rem   android test          run the phone app's tests (tests/test_mobile.py) on Toga's dummy backend
rem Briefcase's JDK, Android SDK and accepted licences live in %DEV_ROOT%\.briefcase. Android
rem gets the Python Briefcase runs on, so it runs on 3.12, not the repo's pin.
setlocal
cd /d "%~dp0"
if not defined BRIEFCASE_HOME set "BRIEFCASE_HOME=%DEV_ROOT%\.briefcase"
set BRIEFCASE=uvx --python 3.12 --from briefcase==0.4.8 briefcase
if /i "%~1"=="dev" (%BRIEFCASE% dev & goto :eof)
if /i "%~1"=="run" (%BRIEFCASE% run android -u %2 %3 & goto :eof)
if /i "%~1"=="apk" (%BRIEFCASE% build android -u & goto :eof)
if /i "%~1"=="test" (uv run --no-project --python 3.12 --with toga-core==0.6.0 --with toga-dummy==0.6.0 python -m unittest tests.test_mobile & goto :eof)
echo Usage: android dev ^| run [-d DEVICE] ^| apk ^| test
exit /b 1
