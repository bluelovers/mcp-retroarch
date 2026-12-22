@echo off
cd /d "%~dp0"
dotenv --override -- uv run pytest %*
