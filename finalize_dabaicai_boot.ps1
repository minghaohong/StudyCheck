$ErrorActionPreference = 'Stop'
$logPath = Join-Path $PSScriptRoot 'finalize_dabaicai_boot.log'
Start-Transcript -Path $logPath -Force

function Run-Bcd {
    param([string[]]$CommandArgs)
    $result = & bcdedit.exe @CommandArgs 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "bcdedit failed: $($CommandArgs -join ' ')`n$($result -join "`n")"
    }
    return $result
}

function New-PeBcdStore {
    param([string]$Store,[string]$LoaderPath)

    if (Test-Path -LiteralPath $Store) {
        attrib.exe -s -h -r $Store | Out-Null
        Remove-Item -LiteralPath $Store -Force
    }
    Run-Bcd -CommandArgs @('/createstore',$Store) | Out-Null
    Run-Bcd -CommandArgs @('/store',$Store,'/create','{bootmgr}','/d','Windows Boot Manager') | Out-Null
    Run-Bcd -CommandArgs @('/store',$Store,'/set','{bootmgr}','device','boot') | Out-Null
    Run-Bcd -CommandArgs @('/store',$Store,'/set','{bootmgr}','locale','zh-CN') | Out-Null
    Run-Bcd -CommandArgs @('/store',$Store,'/set','{bootmgr}','timeout','3') | Out-Null

    Run-Bcd -CommandArgs @('/store',$Store,'/create','{ramdiskoptions}','/d','DaBaiCai PE Ramdisk') | Out-Null
    Run-Bcd -CommandArgs @('/store',$Store,'/set','{ramdiskoptions}','ramdisksdidevice','boot') | Out-Null
    Run-Bcd -CommandArgs @('/store',$Store,'/set','{ramdiskoptions}','ramdisksdipath','\boot\boot.sdi') | Out-Null

    $created = Run-Bcd -CommandArgs @('/store',$Store,'/create','/d','DaBaiCai PE','/application','osloader')
    $match = [regex]::Match(($created -join ' '), '\{[0-9a-fA-F-]{36}\}')
    if (-not $match.Success) { throw 'Could not parse PE loader GUID.' }
    $id = $match.Value

    Run-Bcd -CommandArgs @('/store',$Store,'/set',$id,'device','ramdisk=[boot]\sources\boot.wim,{ramdiskoptions}') | Out-Null
    Run-Bcd -CommandArgs @('/store',$Store,'/set',$id,'osdevice','ramdisk=[boot]\sources\boot.wim,{ramdiskoptions}') | Out-Null
    Run-Bcd -CommandArgs @('/store',$Store,'/set',$id,'path',$LoaderPath) | Out-Null
    Run-Bcd -CommandArgs @('/store',$Store,'/set',$id,'systemroot','\windows') | Out-Null
    Run-Bcd -CommandArgs @('/store',$Store,'/set',$id,'winpe','yes') | Out-Null
    Run-Bcd -CommandArgs @('/store',$Store,'/set',$id,'detecthal','yes') | Out-Null
    Run-Bcd -CommandArgs @('/store',$Store,'/set',$id,'nx','OptIn') | Out-Null
    Run-Bcd -CommandArgs @('/store',$Store,'/set',$id,'locale','zh-CN') | Out-Null
    Run-Bcd -CommandArgs @('/store',$Store,'/displayorder',$id,'/addfirst') | Out-Null
    Run-Bcd -CommandArgs @('/store',$Store,'/default',$id) | Out-Null
}

try {
    $disk = Get-Partition -DriveLetter F | Get-Disk
    $volume = Get-Volume -DriveLetter F
    if ($disk.FriendlyName -ne 'SSK SSK' -or $disk.SerialNumber.Trim() -ne '6M2CUX9T' -or
        $disk.BusType -ne 'USB' -or $disk.Size -lt 460GB -or $disk.Size -gt 470GB -or
        $volume.FileSystemLabel -ne 'PE' -or $volume.FileSystem -ne 'FAT32') {
        throw 'Safety check failed: F: is not the expected SSK PE volume.'
    }

    if (-not (Test-Path -LiteralPath 'F:\sources\boot.wim')) {
        throw 'PE boot image is missing.'
    }

    New-Item -ItemType Directory -Path 'F:\EFI\Microsoft\Boot','F:\EFI\Boot' -Force | Out-Null
    Copy-Item -Path 'C:\Windows\Boot\EFI\*' -Destination 'F:\EFI\Microsoft\Boot' -Recurse -Force
    Copy-Item -LiteralPath 'C:\Windows\Boot\EFI\bootmgfw.efi' -Destination 'F:\EFI\Boot\bootx64.efi' -Force
    Copy-Item -Path 'C:\Windows\Boot\Fonts' -Destination 'F:\EFI\Microsoft\Boot' -Recurse -Force

    New-PeBcdStore -Store 'F:\Boot\BCD' -LoaderPath '\windows\system32\boot\winload.exe'
    New-PeBcdStore -Store 'F:\EFI\Microsoft\Boot\BCD' -LoaderPath '\windows\system32\boot\winload.efi'

    & bootsect.exe /nt60 F: /mbr /force
    if ($LASTEXITCODE -ne 0) { throw 'bootsect failed.' }

    $mustExist = @(
        'F:\bootmgr','F:\Boot\BCD','F:\boot\boot.sdi','F:\sources\boot.wim',
        'F:\EFI\Boot\bootx64.efi','F:\EFI\Microsoft\Boot\BCD',
        'F:\DBC\10PE64.wim','F:\DBC\Driver.7z','F:\DBC\UD.7z'
    )
    foreach ($item in $mustExist) {
        if (-not (Test-Path -LiteralPath $item)) { throw "Missing required file: $item" }
    }

    Run-Bcd -CommandArgs @('/store','F:\Boot\BCD','/enum','all')
    Run-Bcd -CommandArgs @('/store','F:\EFI\Microsoft\Boot\BCD','/enum','all')
    Get-Item -LiteralPath $mustExist | Select-Object FullName,Length,LastWriteTime | Format-Table -AutoSize
    Get-Partition -DriveLetter F | Select-Object DiskNumber,PartitionNumber,DriveLetter,IsActive,Size | Format-List
    Get-Volume -DriveLetter F | Select-Object DriveLetter,FileSystemLabel,FileSystem,HealthStatus,SizeRemaining,Size | Format-List
}
finally {
    Stop-Transcript
}
