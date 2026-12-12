@echo off
rem Puts a shortcut with the app icon on the Desktop and in the Start menu, and gives this folder the icon.
set "APP=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$a=$env:APP; $exe=Join-Path $a 'Gemini Video Summarizer.exe'; $w=New-Object -ComObject WScript.Shell; foreach($d in [Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs')){ $s=$w.CreateShortcut((Join-Path $d 'Gemini Video Summarizer.lnk')); if(Test-Path $exe){$s.TargetPath=$exe}else{$v=Join-Path $a '.venv\Scripts\pythonw.exe'; $s.TargetPath=if(Test-Path $v){$v}else{(Get-Command pythonw).Source}; $s.Arguments='\"'+(Join-Path $a 'gemini_video_summarizer_gui.py')+'\"'}; $s.WorkingDirectory=$a; $s.IconLocation=(Join-Path $a 'assets\app.ico'); $s.Save() }"
attrib -h -s "%APP%desktop.ini" >nul 2>nul
> "%APP%desktop.ini" echo [.ShellClassInfo]
>>"%APP%desktop.ini" echo IconResource=assets\app.ico,0
attrib +h +s "%APP%desktop.ini"
attrib +r "%APP%."
echo Shortcuts created on your Desktop and in the Start menu.
if "%~1"=="" pause
