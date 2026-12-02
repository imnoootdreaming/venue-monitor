param([switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.UI.Notifications.ToastNotification, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml('<toast><visual><binding template="ToastGeneric"><text></text><text></text></binding></visual></toast>')
$fields = $xml.GetElementsByTagName('text')
$null = $fields.Item(0).AppendChild($xml.CreateTextNode($env:BADMINTON_NOTICE_TITLE))
$null = $fields.Item(1).AppendChild($xml.CreateTextNode($env:BADMINTON_NOTICE_BODY))
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
if ($CheckOnly) { return }
try {
    $app = Get-StartApps | Where-Object {
        $_.AppID -eq '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe' -or
        $_.Name -eq 'Windows PowerShell'
    } | Select-Object -First 1
    if (-not $app.AppID) { throw 'Windows PowerShell was not found in Start menu apps.' }
    $notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app.AppID)
    # PowerShell property access can silently return null when a WinRT getter throws.
    try {
        $setting = $notifier.GetType().GetProperty('Setting').GetValue($notifier)
        if ($setting -ne 'Enabled') { throw "Windows notification setting: $setting" }
    } catch {
        # Before this sender's first toast Windows can return ERROR_NOT_FOUND.
        if ($_.Exception.GetBaseException().HResult -ne -2147023728) { throw }
    }
    $notifier.Show($toast)
} catch {
    $cause = $_.Exception.GetBaseException()
    [Console]::Error.WriteLine(('0x{0:X8}: {1}' -f $cause.HResult, $cause.Message))
    exit 1
}
