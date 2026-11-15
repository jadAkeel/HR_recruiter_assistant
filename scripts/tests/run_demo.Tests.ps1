# Run with: powershell -NoProfile -Command "Invoke-Pester ./scripts/tests/run_demo.Tests.ps1 -EnableExit"
# Load only helper definitions, without starting/stopping the real application.
$launcherPath = Join-Path (Split-Path -Parent $PSScriptRoot) 'run_demo.ps1'
$parseErrors = $null
$tokens = $null
$launcherAst = [System.Management.Automation.Language.Parser]::ParseFile($launcherPath, [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count) { throw ($parseErrors.Message -join '; ') }
$launcherAst.FindAll({ param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $false) |
    ForEach-Object { Invoke-Expression $_.Extent.Text }

Describe 'Demo launcher port cleanup' {
    BeforeEach {
        $script:rootDir = 'C:\projects\recruiter'
        $script:BackendPort = 8017
        $script:FrontendPort = 5187
        $script:listeners = @{}
        Mock Write-Info {}
        Mock Start-Sleep {}
    }

    It 'finds the exact local TCP listener' {
        $listener = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, 0)
        try {
            $listener.Start()
            $port = $listener.LocalEndpoint.Port
            @(Get-PortProcessIds -Port $port) -contains $PID | Should Be $true
        } finally { $listener.Stop() }
    }

    It 'does nothing when both project ports are free' {
        Mock Get-PortProcessIds {}
        Mock Invoke-Native { throw 'Must not stop any process' }
        Clear-AppPorts
        Assert-MockCalled Invoke-Native -Times 0 -Exactly -Scope It
    }

    It 'stops a previous project server and waits for its port to be released' {
        $script:listeners[8017] = @($PID)
        Mock Get-PortProcessIds { if ($script:listeners.ContainsKey($Port)) { $script:listeners[$Port] } }
        Mock Test-ProjectPort { $true }
        Mock Invoke-Native { $script:listeners.Clear(); $script:LASTEXITCODE = 0 }
        Clear-AppPorts
        Assert-MockCalled Invoke-Native -Times 1 -Exactly -Scope It
    }

    It 'explains a Windows permission failure instead of claiming the port was freed' {
        $script:listeners[8017] = @($PID)
        Mock Get-PortProcessIds { if ($script:listeners.ContainsKey($Port)) { $script:listeners[$Port] } }
        Mock Test-ProjectPort { $true }
        Mock Invoke-Native { $script:LASTEXITCODE = 1 }
        { Clear-AppPorts } | Should Throw 'Administrator'
    }

    It 'checks both ports before stopping anything and refuses an unrelated app' {
        $script:listeners[8017] = @($PID)
        $script:listeners[5187] = @($PID)
        Mock Get-PortProcessIds { if ($script:listeners.ContainsKey($Port)) { $script:listeners[$Port] } }
        Mock Test-ProjectPort { $Port -eq 8017 }
        Mock Invoke-Native { throw 'Must not stop any process' }
        { Clear-AppPorts } | Should Throw 'another or unrecognized app'
        Assert-MockCalled Invoke-Native -Times 0 -Exactly -Scope It
    }
}

Describe 'Demo launcher project identification' {
    BeforeEach { $script:rootDir = 'C:\projects\recruiter' }

    It 'recognizes a server by its workspace when it is not responding' {
        Mock Get-CimInstance { @{ CommandLine = 'node "C:\projects\recruiter\frontend\node_modules\vite\bin\vite.js"' } }
        Test-ProjectPort -Port 5187 -Service frontend -ProcessIds @(1234) | Should Be $true
    }

    It 'does not confuse a similarly named workspace with this project' {
        Mock Get-CimInstance { @{ CommandLine = 'node "C:\projects\recruiter-other\server.js"' } }
        Mock Invoke-WebRequest { @{ Content = '<title>Another app</title>' } }
        Test-ProjectPort -Port 5187 -Service frontend -ProcessIds @(1234) | Should Be $false
    }

    It 'recognizes this API when Windows hides process command lines' {
        Mock Get-CimInstance { @{ CommandLine = $null } }
        Mock Invoke-RestMethod { @{ info = @{ title = 'AI Recruiter Assistant' } } }
        Test-ProjectPort -Port 8017 -Service backend -ProcessIds @(1234) | Should Be $true
    }

    It 'refuses another API on a selected port' {
        Mock Get-CimInstance { @{ CommandLine = $null } }
        Mock Invoke-RestMethod { @{ info = @{ title = 'ChessNet' } } }
        Test-ProjectPort -Port 8017 -Service backend -ProcessIds @(1234) | Should Be $false
    }
}

Describe 'Demo launcher Docker startup' {
    BeforeEach {
        Mock Write-Info {}
        Mock Write-Warn {}
        Mock Start-Sleep {}
        Mock Test-CommandAvailable { $true }
        Mock Get-DockerDesktopPath { 'C:\Docker\Docker Desktop.exe' }
        Mock Start-Process {}
    }

    It 'reuses a running engine without opening Docker Desktop again' {
        Mock Test-DockerEngine { $true }
        Start-DockerEngine | Should Be $true
        Assert-MockCalled Start-Process -Times 0 -Exactly -Scope It
    }

    It 'opens Docker Desktop hidden and waits for the engine to become ready' {
        $script:engineChecks = 0
        Mock Test-DockerEngine {
            $script:engineChecks++
            return $script:engineChecks -gt 1
        }
        Start-DockerEngine | Should Be $true
        Assert-MockCalled Start-Process -Times 1 -Exactly -Scope It -ParameterFilter {
            $FilePath -eq 'C:\Docker\Docker Desktop.exe' -and $WindowStyle -eq 'Hidden'
        }
        Assert-MockCalled Test-DockerEngine -Times 2 -Exactly -Scope It
    }

    It 'falls back without launching anything when Docker is not installed' {
        Mock Test-CommandAvailable { $false }
        Mock Test-DockerEngine { throw 'Must not probe a missing CLI' }
        Start-DockerEngine | Should Be $false
        Assert-MockCalled Start-Process -Times 0 -Exactly -Scope It
    }

    It 'falls back if Docker Desktop cannot be found' {
        Mock Test-DockerEngine { $false }
        Mock Get-DockerDesktopPath { $null }
        Start-DockerEngine | Should Be $false
        Assert-MockCalled Start-Process -Times 0 -Exactly -Scope It
    }

    It 'reports an engine startup timeout instead of waiting indefinitely' {
        Mock Test-DockerEngine { $false }
        Start-DockerEngine -TimeoutSeconds 0 | Should Be $false
        Assert-MockCalled Start-Process -Times 1 -Exactly -Scope It
    }
}

Describe 'Demo launcher native port cleanup' {
    It 'captures a successful native exit code after a previous failure' {
        $script:LASTEXITCODE = 1
        $null = Invoke-Native { python -c 'pass' }
        $script:LASTEXITCODE | Should Be 0
    }

    It 'releases a real project listener and stops its process tree' {
        $script:rootDir = $TestDrive
        $serverPath = Join-Path $TestDrive 'launcher-test-server.js'
        $portPath = Join-Path $TestDrive 'listener-port.txt'
        Set-Content -LiteralPath $serverPath -Encoding ASCII -Value @'
const http = require('http');
const fs = require('fs');
http.createServer((req, res) => res.end('<title>AI Recruiter Assistant</title>'))
  .listen(0, '127.0.0.1', function () {
    fs.writeFileSync(process.argv[2], String(this.address().port));
  });
'@
        $server = Start-Process -WindowStyle Hidden -PassThru -FilePath (Get-Command node).Source `
            -ArgumentList @("`"$serverPath`"", "`"$portPath`"")
        $reservation = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, 0)
        try {
            $deadline = (Get-Date).AddSeconds(5)
            while (-not (Test-Path -LiteralPath $portPath) -and (Get-Date) -lt $deadline) {
                Start-Sleep -Milliseconds 100
            }
            Test-Path -LiteralPath $portPath | Should Be $true
            $script:FrontendPort = [int](Get-Content -LiteralPath $portPath)
            $reservation.Start()
            $script:BackendPort = $reservation.LocalEndpoint.Port
            $reservation.Stop()
            Clear-AppPorts
            @(Get-PortProcessIds -Port $script:FrontendPort).Count | Should Be 0
            $server.WaitForExit(3000) | Should Be $true
        } finally {
            $reservation.Stop()
            if (-not $server.HasExited) { $server.Kill() }
        }
    }
}
