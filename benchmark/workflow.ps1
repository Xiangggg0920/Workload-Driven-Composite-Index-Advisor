function Invoke-ProjectPython {
    # Windows PowerShell 5.1 can turn native stderr (including progress) into errors.
    $savedPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        & $python -B @args
        $code = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $savedPreference
    }
    if ($code -ne 0) { throw "Python exited with code $code. Check the message above." }
}
