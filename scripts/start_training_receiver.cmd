@echo off
cd /d "%~dp0.."
"..\Scripts\python.exe" -B -m edge_vision.training_receiver --root data\training_receiver --port 8091
