@echo off
rem Coteja tudo o que esta em Inputs\ e ainda nao tem resultado em Outputs\ (aceita as mesmas opcoes: --painel, --forcar...)
cd /d "%~dp0"
python -m cotejo %*
pause
