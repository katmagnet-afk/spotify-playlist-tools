@echo off
rem Opens the Playlist Tools window. Keep this in the Sample Finder folder.
cd /d "%~dp0"
where pyw >nul 2>nul && (start "" pyw "playlist_tools.pyw") || (start "" py "playlist_tools.pyw")
