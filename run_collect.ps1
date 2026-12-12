# Token'i gizli olarak sorar (ekranda gorunmez), sadece bu oturumun bellegine koyar,
# sonra tam toplamayi baslatir. Token hicbir dosyaya yazilmaz.
$secure = Read-Host "GitHub token'ini yapistir ve Enter'a bas" -AsSecureString
$bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
$env:GITHUB_TOKEN = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
[Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
$env:PYTHONIOENCODING = "utf-8"
python collect.py
Remove-Item Env:GITHUB_TOKEN   # is bitince token'i bellekten sil
