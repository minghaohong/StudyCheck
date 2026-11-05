$ErrorActionPreference = 'Stop'
$logPath = Join-Path $PSScriptRoot 'install_dabaicai_pe.log'
Start-Transcript -Path $logPath -Force

function Invoke-BcdEdit {
    param([string[]]$Arguments)
    $output = & bcdedit.exe @Arguments 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "bcdedit failed: $($Arguments -join ' ')`n$($output -join "`n")"
    }
    return $output
}

function Configure-PeStore {
    param(
        [string]$Store,
        [string]$LoaderPath
    )

    & bcdedit.exe /store $Store /create '{ramdiskoptions}' | Out-Null
    Invoke-BcdEdit @('/store',$Store,'/set','{ramdiskoptions}','description','DaBaiCai PE Ramdisk') | Out-Null
    Invoke-BcdEdit @('/store',$Store,'/set','{ramdiskoptions}','ramdisksdidevice','partition=F:') | Out-Null
    Invoke-BcdEdit @('/store',$Store,'/set','{ramdiskoptions}','ramdisksdipath','\boot\boot.sdi') | Out-Null

    $created = Invoke-BcdEdit @('/store',$Store,'/create','/d','DaBaiCai PE','/application','osloader')
    $joined = $created -join ' '
    $match = [regex]::Match($joined, '\{[0-9a-fA-F-]{36}\}')
    if (-not $match.Success) {
        throw "Could not parse the PE loader identifier from: $joined"
    }
    $id = $match.Value

    Invoke-BcdEdit @('/store',$Store,'/set',$id,'device','ramdisk=[boot]\sources\boot.wim,{ramdiskoptions}') | Out-Null
    Invoke-BcdEdit @('/store',$Store,'/set',$id,'osdevice','ramdisk=[boot]\sources\boot.wim,{ramdiskoptions}') | Out-Null
    Invoke-BcdEdit @('/store',$Store,'/set',$id,'path',$LoaderPath) | Out-Null
    Invoke-BcdEdit @('/store',$Store,'/set',$id,'systemroot','\windows') | Out-Null
    Invoke-BcdEdit @('/store',$Store,'/set',$id,'winpe','yes') | Out-Null
    Invoke-BcdEdit @('/store',$Store,'/set',$id,'detecthal','yes') | Out-Null
    Invoke-BcdEdit @('/store',$Store,'/set',$id,'nx','OptIn') | Out-Null
    Invoke-BcdEdit @('/store',$Store,'/displayorder',$id,'/addfirst') | Out-Null
    Invoke-BcdEdit @('/store',$Store,'/default',$id) | Out-Null
    Invoke-BcdEdit @('/store',$Store,'/timeout','3') | Out-Null
}

try {
    $disk = Get-Partition -DriveLetter F | Get-Disk
    if ($disk.FriendlyName -ne 'SSK SSK' -or
        $disk.SerialNumber.Trim() -ne '6M2CUX9T' -or
        $disk.BusType -ne 'USB' -or
        $disk.Size -lt 460GB -or
        $disk.Size -gt 470GB) {
        throw 'Safety check failed: F: is not the expected SSK USB disk.'
    }

    $peVolume = Get-Volume -DriveLetter F
    if ($peVolume.FileSystemLabel -ne 'PE' -or $peVolume.FileSystem -ne 'FAT32') {
        throw 'Safety check failed: F: is not the expected PE FAT32 volume.'
    }

    $sourceRoot = 'C:\Users\hong2\Downloads\DaBaiCai_2610\DaBaiCai\Data\SbgDBC'
    $wimSource = Join-Path $sourceRoot '10PE64.wim'
    if (-not (Test-Path -LiteralPath $wimSource)) {
        throw 'DaBaiCai PE image is missing.'
    }

    New-Item -ItemType Directory -Path 'F:\sources','F:\boot','F:\DBC' -Force | Out-Null
    Copy-Item -LiteralPath $wimSource -Destination 'F:\sources\boot.wim' -Force
    Copy-Item -LiteralPath 'C:\Windows\Boot\DVD\PCAT\boot.sdi' -Destination 'F:\boot\boot.sdi' -Force
    Copy-Item -Path (Join-Path $sourceRoot '*') -Destination 'F:\DBC' -Recurse -Force

    & bcdboot.exe 'C:\Windows' /s F: /f ALL
    if ($LASTEXITCODE -ne 0) {
        throw 'bcdboot failed to install Windows boot files.'
    }

    Configure-PeStore -Store 'F:\Boot\BCD' -LoaderPath '\windows\system32\boot\winload.exe'
    Configure-PeStore -Store 'F:\EFI\Microsoft\Boot\BCD' -LoaderPath '\windows\system32\boot\winload.efi'

    $required = @(
        'F:\bootmgr',
        'F:\Boot\BCD',
        'F:\boot\boot.sdi',
        'F:\sources\boot.wim',
        'F:\EFI\Boot\bootx64.efi',
        'F:\EFI\Microsoft\Boot\BCD',
        'F:\DBC\10PE64.wim',
        'F:\DBC\Driver.7z',
        'F:\DBC\UD.7z'
    )
    foreach ($path in $required) {
        if (-not (Test-Path -LiteralPath $path)) {
            throw "Verification failed; missing $path"
        }
    }

    Get-Item -LiteralPath $required | Select-Object FullName,Length,LastWriteTime | Format-Table -AutoSize
    Get-Partition -DriveLetter F | Select-Object DiskNumber,PartitionNumber,DriveLetter,IsActive,Size | Format-List
    Get-Volume -DriveLetter F | Select-Object DriveLetter,FileSystemLabel,FileSystem,HealthStatus,SizeRemaining,Size | Format-List
}
finally {
    Stop-Transcript
}
