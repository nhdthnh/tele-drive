@echo off
rem Chạy TGDrive cho điện thoại / laptop khác qua Tailscale hoặc mạng LAN.
rem Đặt lối tắt của file này vào thư mục shell:startup để tự chạy khi đăng nhập Windows.
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -m tgdrive serve-lan
) else (
  python -m tgdrive serve-lan
)
pause
