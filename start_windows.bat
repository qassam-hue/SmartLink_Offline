@echo off
chcp 65001 >nul
title SmartLink Offline Server
echo ========================================================
echo   SmartLink Offline - تشغيل نقطة النقل بدون إنترنت
echo ========================================================
where python >nul 2>nul
if %errorlevel% neq 0 (
    echo [خطأ] لم يتم العثور على Python 3 في الجهاز.
    echo ثبت Python 3 من python.org ثم أعد المحاولة.
    pause
    exit /b 1
)
python "%~dp0server.py" 8080
pause
