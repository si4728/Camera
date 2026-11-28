@echo off
cd /d "%~dp0.."
"..\Scripts\python.exe" -B -m edge_vision.server --config config\cameras.json --port 8080
