' 隐藏控制台启动提醒器（双击运行即可）
' 优先用本机安装目录下的 pythonw.exe，找不到再退回 PATH 里的 pythonw
sh = CreateObject("WScript.Shell")
pyw = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe")
script = Replace(WScript.ScriptFullName, "start.vbs", "reminder.py")
If CreateObject("Scripting.FileSystemObject").FileExists(pyw) Then
    sh.Run """" & pyw & """ """ & script & """", 0, False
Else
    sh.Run "pythonw """ & script & """", 0, False
End If
