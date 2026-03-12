@echo off
title Civic Ledger - Smart City Portal
echo.
echo ============================================
echo   CIVIC LEDGER - Chennai Smart City Portal
echo ============================================
echo.
echo  Starting Flask server...
echo  The website will open in your browser shortly.
echo.

:: Open the login page in the default browser after a 2-second delay
start "" cmd /c "timeout /t 3 /nobreak >nul && start http://127.0.0.1:5000/"

:: Start the Flask backend
python app.py

:: If Flask exits, pause so user can see error
echo.
echo [!] Server stopped. Press any key to close.
pause >nul
