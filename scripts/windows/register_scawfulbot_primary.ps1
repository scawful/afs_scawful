# Run once in the verified MM service directory. Existing Relay and tunnel tasks stay untouched.
$ErrorActionPreference = 'Stop'
$name = 'AFS-Scawfulbot-Primary'
$python = 'C:\Python312\python.exe'
$server = Join-Path $PSScriptRoot 'scawfulbot_primary.py'
if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) { throw "Task already registered: $name" }
if (Get-NetTCPConnection -State Listen -LocalPort 1234,18769 -ErrorAction SilentlyContinue) { throw 'Listener conflict' }
if (!(Test-Path $python) -or !(Test-Path $server)) { throw 'Missing interpreter or primary' }
if ((Get-FileHash 'D:\Tools\llama.cpp-qwen4-b12973\llama-server.exe').Hash -ne 'fd2a127789a53b5e45139e0f590cff856a985c2b6abd19c2d6c5df35178309b3') { throw 'Check inference executable revision' }
& $python -I -B -c "import pathlib, sys; compile(pathlib.Path(sys.argv[1]).read_bytes(), sys.argv[1], 'exec')" $server
if ($LASTEXITCODE -ne 0) { throw 'Invalid primary script' }
$uid = (Get-ScheduledTask -TaskName 'Halext-Tunnel-LMStudio').Principal.UserId
$principal = New-ScheduledTaskPrincipal -UserId $uid -LogonType S4U -RunLevel Limited
$action = New-ScheduledTaskAction -Execute $python -Argument ('-I -B "' + $server + '"') -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -AtStartup
$trigger.Delay = 'PT1M'
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -StartWhenAvailable -RestartInterval (New-TimeSpan -Minutes 1) -RestartCount 3
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'Pinned Scawfulbot RTC loopback provider for NEXUS. GPU worker expires after 120 seconds idle.' | Out-Null
Start-ScheduledTask -TaskName $name
Get-ScheduledTask -TaskName $name | Select-Object TaskName,State
