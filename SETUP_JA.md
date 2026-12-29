# ROボス討伐管理 Windows 11 セットアップ手順

## 0. 配置構成
- ROUTER: 192.168.1.1、DHCP 192.168.1.2～51
- NAS: 192.168.1.52
- IIS: 192.168.1.53
- アプリ: C:\ROBoss\app.py
- DB: C:\ROBoss\data\boss.db
- iPhone/PC: http://192.168.1.53/  （IIS設定後）

## 1. Pythonをインストール
1. https://www.python.org/downloads/windows/ からWindows用のサポート中のPythonを入手してインストール。`py --version`で確認。
2. ZIP内の `ro_boss_app` の中身を `C:\ROBoss` にコピー。
3. コマンドプロンプトを開いて以下を実行。

```bat
cd /d C:\ROBoss
py -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

インストールするOSSはFlask、Waitressとそれらの依存パッケージです。SQLiteはPythonの標準ライブラリを使います。ネットワーク接続が必要です。バージョンの厳密固定を希望する場合は動作確認後に `pip freeze` を保存してください。

## 2. Python側の起動・単体試験

```bat
cd /d C:\ROBoss
.venv\Scripts\waitress-serve.exe --host=127.0.0.1 --port=8080 app:app
```

同じPCのブラウザで `http://127.0.0.1:8080/` を開きます。初期状態はマスターが空です。まずボス→出現マップ→キャラクター→アイテム→ボス別アイテムを登録してください。

Waitressは127.0.0.1のみで待ち受けます。IISを通さずにLANへ直接公開しません。Flaskの開発サーバーは常用しません。

## 3. IISの有効化
1. Windows 11の「Windowsの機能の有効化または無効化」を開きます（Win+R → `optionalfeatures`）。
2. 「インターネット インフォメーション サービス」を有効化。
3. 「Web管理ツール」→「IIS管理コンソール」を有効化。
4. 「World Wide Web サービス」→「HTTP共通機能」の静的コンテンツ等を有効化。
5. OKを押し、必要なら再起動。
6. `http://localhost/` でIIS既定ページが表示されるか確認。

## 4. IISとPythonの接続
1. Microsoft公式のIIS URL Rewrite ModuleとApplication Request Routing (ARR)を入手しインストール。
2. `inetmgr` でIISマネージャーを起動。
3. サーバー名を選択 →「Application Request Routing Cache」→「Server Proxy Settings」→「Enable Proxy」をオン。
4. 「Default Web Site」を選択 →「URL Rewrite」→「Add Rules」→「Reverse Proxy」。
5. 転送先に `127.0.0.1:8080` を入力して保存。今回はサイトのルート `/` にアプリを配置します。
6. `http://localhost/` でROボス管理画面が表示されるか確認。

IISのURL Rewrite / ARRはWindows標準のIISとは別途取得が必要です。公式説明: https://learn.microsoft.com/ja-jp/iis/extensions/url-rewrite-module/reverse-proxy-with-url-rewrite-v2-and-application-request-routing

## 5. PCの固定IPとファイアウォール
- IIS PCを192.168.1.53 / 255.255.255.0、ゲートウェイ192.168.1.1、DNS192.168.1.1に設定（現在のネットワーク設定と未使用アドレスを確認）。
- Windows Defenderファイアウォールの受信規則でTCP 80をプライベートネットワークのみ許可。可能ならリモートIPを192.168.1.0/24に限定。
- ROUTERのWAN側ポート開放、UPnPによる外部公開は行わない。
- 別PC・同じ家庭内Wi-FiのiPhoneから `http://192.168.1.53/` を開いて動作確認。
- HTTPSではないため家庭内LANに限定し、ゲストWi-Fiや信頼できない端末からのアクセスを許可しない。

## 6. Windowsログオン後の自動起動
タスクスケジューラで「タスクの作成」を選択。Windowsログオン時に実行、開始プログラムは `C:\ROBoss\.venv\Scripts\waitress-serve.exe`、引数は `--host=127.0.0.1 --port=8080 app:app`、開始フォルダは `C:\ROBoss`。自動起動をテストしてください。
PCログオン前から起動させたい場合は、専用のサービスアカウントとサービス管理ツールによる別途設定が必要です。タスクスケジューラの実行ユーザーがNASにアクセスできるかも確認してください。

## 7. NASへのバックアップ
アプリの「設定」で `\\192.168.1.52\共有名\ROBackup` を指定してバックアップ実行。NASの共有名は実際の名前に変更してください。Waitress実行ユーザーに書き込み権限が必要です。
DB本体はPCローカルに置きます。画像は `C:\ROBoss\data\images` に保存されるため、**画像フォルダも別途NASにコピー**してください。DBバックアップだけでは画像は復元できません。

## 8. 初期版の仕様・注意
- ボス＋マップごとに討伐、出現確認、不在を記録。キャラクターの所有者で家族を識別。
- 固定時間または最短～最長の一様分布。出現確認後の不在や最長後の不在は推定討伐時刻を使った参考値として表示。
- メンテナンス中もタイマーを進め、メンテ中の他者討伐は想定しません。メンテナンス日変更はマスターで手動管理。
- 実際の他者討伐時刻は不明なので推定確率は現実の存在確率を保証しません。推定値が複数周期にわたる場合は特に不確実です。
- ボス画像・ドロップ率・スキルなどは手動入力。外部データの自動取得なし。
- ログイン認証なし。LAN内での利用に限定し、インターネットに公開しないでください。
- 初期版はマスター削除を用意していません。不要なボス・マップ・キャラは「有効」のチェックを外してください。
- 登録率は1回の討伐ごとに独立抽選と仮定して期待値1/pを計算。確率の出典は利用者が登録してください。
- 初期版では、定期バックアップ、操作ログ、画像バックアップ、マスターの競合編集制御、複雑なメンテナンス例外の自動確率補正は未実装です。手動バックアップと時刻計算をまず検証してください。

## 9. 公式参照
- Python: https://www.python.org/downloads/windows/
- Flask: https://flask.palletsprojects.com/en/stable/
- Waitress: https://flask.palletsprojects.com/en/stable/deploying/waitress/
- IIS ARR/Rewrite: https://learn.microsoft.com/ja-jp/iis/extensions/url-rewrite-module/reverse-proxy-with-url-rewrite-v2-and-application-request-routing
