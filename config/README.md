# config/

存放 Google OAuth 認證檔案（已加入 .gitignore，不會上傳）。

## 需要的檔案

### credentials.json
從 Google Cloud Console 下載的 OAuth 2.0 用戶端 JSON：
1. 前往 https://console.cloud.google.com
2. APIs & Services > Credentials
3. 建立 OAuth 2.0 Client ID（Desktop App）
4. 下載 JSON 命名為 credentials.json

### token.json
首次執行授權後自動生成。
