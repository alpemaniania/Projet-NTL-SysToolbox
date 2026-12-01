# Droits de lecture du compte svc-ntltoolbox sur DC01 (PowerShell administrateur).
# WMI root\cimv2, compteurs de performance et etat de NTDS, DNS, Netlogon, Kdc.
# Rejouable sans risque. Le compte ne peut ni arreter ni modifier un service.
$ErrorActionPreference = 'Stop'
$sid = (Get-ADUser svc-ntltoolbox).SID.Value
$w = @{ Namespace = 'root\cimv2'; Path = '__systemsecurity=@' }
$sd = (Invoke-WmiMethod @w -Name GetSecurityDescriptor).Descriptor
if (-not ($sd.DACL | Where-Object { $_.Trustee.SidString -eq $sid })) {
    $t = ([wmiclass]'root\cimv2:Win32_Trustee').CreateInstance(); $t.SidString = $sid
    $a = ([wmiclass]'root\cimv2:Win32_Ace').CreateInstance()
    $a.AccessMask = 0x21; $a.AceFlags = 2; $a.AceType = 0; $a.Trustee = $t
    $sd.DACL += $a.PSObject.ImmediateBaseObject
    'WMI : ' + (Invoke-WmiMethod @w -Name SetSecurityDescriptor -ArgumentList $sd.PSObject.ImmediateBaseObject).ReturnValue
}
foreach ($s in 'scmanager', 'NTDS', 'DNS', 'Netlogon', 'Kdc') {
    $d = (sc.exe sdshow $s | Where-Object { $_ }) -join ''
    if ($d -notmatch [regex]::Escape($sid)) {
        $m = if ($s -eq 'scmanager') { 'CCLCRPRC' } else { 'CCLCSWLOCRRC' }
        $n = $d -replace '^D:(P|AI|AR)*', ('$0' + "(A;;$m;;;$sid)")
        $s + ' : ' + ((sc.exe sdset $s $n) -join ' ').Trim()
    }
}
if (-not (Get-ADGroupMember 'S-1-5-32-558' | Where-Object { $_.SID.Value -eq $sid })) { Add-ADGroupMember -Identity 'S-1-5-32-558' -Members svc-ntltoolbox }
'termine'
