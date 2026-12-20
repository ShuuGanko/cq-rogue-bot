param(
    [Parameter(Mandatory=$true)][string]$Title,
    [Parameter(Mandatory=$true)][string]$Message,
    [int]$Seconds = 12
)
$ErrorActionPreference = 'SilentlyContinue'
try {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing
    $notify = New-Object System.Windows.Forms.NotifyIcon
    $notify.Icon = [System.Drawing.SystemIcons]::Warning
    $notify.Visible = $true
    $notify.BalloonTipTitle = $Title
    $notify.BalloonTipText = $Message
    $notify.BalloonTipIcon = [System.Windows.Forms.ToolTipIcon]::Warning
    $notify.ShowBalloonTip($Seconds * 1000)
    [System.Media.SystemSounds]::Exclamation.Play()
    Start-Sleep -Seconds ($Seconds + 1)
    $notify.Visible = $false
    $notify.Dispose()
} catch {
    # If anything fails, make sure the caller still has a non-zero exit code.
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
