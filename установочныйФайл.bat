@echo off
chcp 65001 > nul
title Установка Python и библиотек для Slime RNG

echo === Проверка установки Python ===
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo Python не найден. Запускаю автоматическую установку через winget...
    winget install -e --id Python.Python.3.12 --scope machine --silent --accept-package-agreements --accept-source-agreements

    if %errorlevel% neq 0 (
        echo.
        echo [!] Не удалось установить Python автоматически.
        echo Скачай его вручную с сайта python.org и при установке ОБЯЗАТЕЛЬНО поставь галочку "Add Python to PATH".
        pause
        exit /b
    )
    echo Python успешно установлен!
    echo Закрой это окно и запусти установочныйФайл.bat ещё раз ^(ПКМ - Запуск от имени администратора^),
    echo чтобы обновились системные пути и установились библиотеки.
    pause
    exit /b
)

echo Python найден!
echo.
echo === Установка библиотеки pynput ===
python -m pip install --upgrade pip
python -m pip install pynput

echo.
echo [ГОТОВО] Всё установлено! Теперь можно запускать скрипт через slimeRNG.bat.
pause
