Option Explicit

Dim fso, shell, root, desktop, targetPath, guiPath, shortcutPath, shortcut

If WScript.Arguments.Count < 1 Then
    WScript.Quit 2
End If

Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

root = fso.GetAbsolutePathName(WScript.Arguments(0))
targetPath = fso.BuildPath(root, "cpy\pythonw.exe")
guiPath = fso.BuildPath(root, "src\gui.py")

If Not fso.FileExists(targetPath) Then
    WScript.Quit 3
End If
If Not fso.FileExists(guiPath) Then
    WScript.Quit 4
End If

desktop = shell.SpecialFolders("Desktop")
shortcutPath = fso.BuildPath(desktop, "LtMAO.lnk")

Set shortcut = shell.CreateShortcut(shortcutPath)
shortcut.TargetPath = targetPath
shortcut.Arguments = Chr(34) & guiPath & Chr(34)
shortcut.WorkingDirectory = root
shortcut.Description = "LtMAO"
shortcut.WindowStyle = 1
shortcut.Save

WScript.Quit 0
