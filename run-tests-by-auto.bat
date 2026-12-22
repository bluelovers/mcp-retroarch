@echo off
cd /d "%~dp0"
dotenv --override -- ynpx find-py-cli run -- pytest %*
