# Use the release owner's per-user Windows CNG key. Never copy private key material.
[CmdletBinding(DefaultParameterSetName="Sign")]
param(
    [Parameter(Mandatory,ParameterSetName="Initialize")][switch]$Initialize,
    [Parameter(Mandatory,ParameterSetName="Sign")][string]$Payload,
    [Parameter(Mandatory,ParameterSetName="Public")][switch]$PublicKey
)
$ErrorActionPreference = "Stop"
$name = "GUVStudio.Releases.RSA3072.v1"
$provider = [System.Security.Cryptography.CngProvider]::MicrosoftSoftwareKeyStorageProvider
if ($Initialize) {
    if ([System.Security.Cryptography.CngKey]::Exists($name, $provider)) {
        throw "A signing key already exists. Use -PublicKey to view its public part."
    }
    $config = [System.Security.Cryptography.CngKeyCreationParameters]::new()
    $config.Provider = $provider
    $config.ExportPolicy = [System.Security.Cryptography.CngExportPolicies]::None
    $config.KeyUsage = [System.Security.Cryptography.CngKeyUsages]::Signing
    $config.Parameters.Add([System.Security.Cryptography.CngProperty]::new(
        "Length", [BitConverter]::GetBytes([int]3072), [System.Security.Cryptography.CngPropertyOptions]::None))
    $key = [System.Security.Cryptography.CngKey]::Create([System.Security.Cryptography.CngAlgorithm]::Rsa, $name, $config)
} else {
    $key = [System.Security.Cryptography.CngKey]::Open($name, $provider)
}
try {
    if ($key.KeySize -ne 3072 -or $key.ExportPolicy -ne [System.Security.Cryptography.CngExportPolicies]::None) {
        throw "Unexpected signing key policy"
    }
    if ($PublicKey -or $Initialize) {
        [Convert]::ToBase64String($key.Export([System.Security.Cryptography.CngKeyBlobFormat]::GenericPublicBlob))
    } else {
        $rsa = [System.Security.Cryptography.RSACng]::new($key)
        try {
            $raw = [Convert]::FromBase64String($Payload)
            $prefix = [Text.Encoding]::ASCII.GetString($raw, 0, [Math]::Min($raw.Length, 21))
            if ($raw.Length -gt 16384 -or !$prefix.StartsWith("GUVStudio-Update-v1" + [char]10)) {
                throw "Only GUV Studio update manifests can be signed."
            }
            [Convert]::ToBase64String($rsa.SignData($raw,
                [System.Security.Cryptography.HashAlgorithmName]::SHA256,
                [System.Security.Cryptography.RSASignaturePadding]::Pkcs1))
        } finally { $rsa.Dispose() }
    }
} finally { $key.Dispose() }
