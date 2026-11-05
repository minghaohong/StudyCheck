$ErrorActionPreference = 'Stop'

$logPath = Join-Path $PSScriptRoot 'partition_ssk_pe_data.log'
Start-Transcript -Path $logPath -Force

try {
    $matches = @(Get-Disk | Where-Object {
        $_.FriendlyName -eq 'SSK SSK' -and
        $_.SerialNumber.Trim() -eq '6M2CUX9T' -and
        $_.BusType -eq 'USB' -and
        $_.Size -gt 460GB -and
        $_.Size -lt 470GB
    })

    if ($matches.Count -ne 1) {
        throw "Safety check failed: expected exactly one matching SSK USB disk, found $($matches.Count)."
    }

    $disk = $matches[0]
    if ($disk.IsBoot -or $disk.IsSystem) {
        throw 'Safety check failed: the target is marked as a boot or system disk.'
    }

    if ($disk.IsOffline) {
        Set-Disk -Number $disk.Number -IsOffline $false
    }
    if ($disk.IsReadOnly) {
        Set-Disk -Number $disk.Number -IsReadOnly $false
    }

    Clear-Disk -Number $disk.Number -RemoveData -RemoveOEM -Confirm:$false
    Initialize-Disk -Number $disk.Number -PartitionStyle MBR

    $pe = New-Partition -DiskNumber $disk.Number -Size 16GB -AssignDriveLetter -IsActive
    Format-Volume -Partition $pe -FileSystem FAT32 -NewFileSystemLabel 'PE' -Confirm:$false -Force

    $data = New-Partition -DiskNumber $disk.Number -UseMaximumSize -AssignDriveLetter
    Format-Volume -Partition $data -FileSystem NTFS -NewFileSystemLabel 'BACKUP_DATA' -Confirm:$false -Force

    Get-Disk -Number $disk.Number | Format-List Number,FriendlyName,SerialNumber,BusType,PartitionStyle,OperationalStatus,HealthStatus,Size
    Get-Partition -DiskNumber $disk.Number | Format-Table PartitionNumber,DriveLetter,IsActive,Type,Size -AutoSize
    Get-Volume | Where-Object { $_.FileSystemLabel -in @('PE','BACKUP_DATA') } | Format-Table DriveLetter,FileSystemLabel,FileSystem,HealthStatus,SizeRemaining,Size -AutoSize
}
finally {
    Stop-Transcript
}
