@echo off
rem Shenlun Xingkai Practice Desk launcher (ASCII only; path resolved at runtime)
setlocal
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
set "IDX=%ROOT%\index.html"
set "EDGE=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
if not exist "%EDGE%" set "EDGE=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command "$idx='%IDX%'; $edge='%EDGE%'; if(-not (Test-Path -LiteralPath $idx)){ exit 1 }; $u=[System.Uri]::new($idx).AbsoluteUri; if(Test-Path -LiteralPath $edge){ Start-Process -FilePath $edge -ArgumentList @('--app='+$u,'--window-size=1440,940') } else { Start-Process $u }"
if errorlevel 1 (
  echo index.html not found: %IDX%
  pause
)
endlocal
