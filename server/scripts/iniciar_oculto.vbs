' Inicia o servidor da assistente sem abrir janela (usado pelo iniciar_com_windows.bat).
Set fso = CreateObject("Scripting.FileSystemObject")
serverDir = fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName))
Set shell = CreateObject("WScript.Shell")
shell.CurrentDirectory = serverDir
shell.Run """" & serverDir & "\.venv\Scripts\pythonw.exe"" run.py --background", 0, False
