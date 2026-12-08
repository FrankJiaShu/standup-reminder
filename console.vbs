' 久坐提醒器控制台启动器：
' 1) 确保提醒器在后台运行（已在跑则单实例锁自动退出重复进程，无害）
' 2) 等 HTTP 服务就绪
' 3) 用 Edge/Chrome 的 --app 模式打开控制台独立窗口（无地址栏，像桌面应用）
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
Q = Chr(34)

' 1) 拉起提醒器：依次探测常见 pythonw 位置，找不到再退回 PATH 里的 pythonw
appDir = Left(WScript.ScriptFullName, InStrRev(WScript.ScriptFullName, "\"))
cands = Array( _
    sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe"), _
    sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python311\pythonw.exe"), _
    sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\Programs\Python\Python310\pythonw.exe"), _
    sh.ExpandEnvironmentStrings("%ProgramFiles%\Python312\pythonw.exe"), _
    "pythonw")
pyw = "pythonw"
For Each c In cands
    If fso.FileExists(c) Then
        pyw = c
        Exit For
    End If
Next
sh.Run Q & pyw & Q & " " & Q & appDir & "reminder.py" & Q, 0, False

' 2) 等服务就绪（最多 8 秒，就绪即提前打开）
url = "http://127.0.0.1:8767/remind/"
Set http = CreateObject("MSXML2.XMLHTTP.6.0")
For i = 1 To 16
    WScript.Sleep 500
    On Error Resume Next
    http.open "GET", url & "api/state", False
    http.send
    ok = (Err.Number = 0 And http.status = 200)
    On Error GoTo 0
    If ok Then Exit For
Next

' 3) Edge/Chrome --app 独立窗口；都没有则系统默认浏览器兜底
' 3 秒防抖：连续双击快捷方式只开一个窗口
lock = sh.ExpandEnvironmentStrings("%APPDATA%") & "\StandupReminder\.console_opened"
On Error Resume Next
If fso.FileExists(lock) Then
    If DateDiff("s", fso.GetFile(lock).DateLastModified, Now) < 3 Then WScript.Quit
End If
fso.CreateTextFile(lock, True).Close
On Error GoTo 0

edge = sh.ExpandEnvironmentStrings("%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe")
If Not fso.FileExists(edge) Then edge = sh.ExpandEnvironmentStrings("%ProgramFiles%\Microsoft\Edge\Application\msedge.exe")
If Not fso.FileExists(edge) Then edge = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe")
If Not fso.FileExists(edge) Then edge = sh.ExpandEnvironmentStrings("%ProgramFiles%\Google\Chrome\Application\chrome.exe")

If fso.FileExists(edge) Then
    sh.Run Q & edge & Q & " --app=" & Q & url & Q, 1, False
Else
    sh.Run "rundll32 url.dll,FileProtocolHandler " & url, 1, False
End If
