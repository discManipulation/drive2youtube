# Drive→YouTube自動投稿

GoogleDriveに保存された動画を自動でYoutubeにアップロードしてくれます
- 単一のディレクトリを定期的に参照し，動画が追加されれば管理シートに追加します
- シートに追加された動画を単一の再生リストに限定公開でアップロードします

drive管理者(アカウントA)とGitHub実行者(アカウントB)は別ユーザで動作します．

A・Bが同一アカウントならdriveでの共有メールアドレス・権限設定は不要です


## 全体像

```
Aのアカウント: Driveフォルダ(動画) + 管理シート  ──共有──▶ Bのアカウント
Bのアカウント: OAuth認証情報(refresh_token) ──登録──▶ GitHub Secrets
GitHub(Public repo): 20分おきcronでActionsが起動
  → Driveフォルダをスキャン → シートに未登録の動画を検出
  → YouTubeへ限定公開でアップロード
  → 指定の再生リストに追加
  → シートのstatusをdoneに更新
```


# セットアップ
## 1. Google Cloud プロジェクトの準備

### 1-1. プロジェクト作成

1. https://console.cloud.google.com/ にアクセス（Bのアカウントでログイン）
2. 画面上部のプロジェクト選択メニュー →「新しいプロジェクト」
3. プロジェクト名を入力（例：`drive-to-youtube`）→「作成」
4. 作成後、画面上部のプロジェクト選択メニューで今作ったプロジェクトを選択しておく（以降の作業はすべてこのプロジェクト内で行う）

### 1-2. 必要なAPIを有効化

左上のメニュー →「APIとサービス」→「ライブラリ」で、以下を検索してそれぞれ「有効にする」をクリック：

- **YouTube Data API v3**
- **Google Drive API**
- **Google Sheets API**

### 1-3. OAuth同意画面の設定

1. 「APIとサービス」→「OAuth同意画面」（Google Auth platform / Branding と表示される場合もあります）
2. User Type は **「外部」** を選択して「作成」
3. 必須項目を入力：
   - アプリ名（例：`video-auto-uploader`。何でも構いません）
   - ユーザーサポートメール：自分（Bの）メールアドレス
   - デベロッパーの連絡先情報：同じく自分のメールアドレス
4. 「保存して次へ」で進む
5. **スコープ**の設定画面で「スコープを追加または削除」をクリックし、以下4つを検索して追加：
   - `https://www.googleapis.com/auth/youtube.upload`
   - `https://www.googleapis.com/auth/youtube`
   - `https://www.googleapis.com/auth/drive.readonly`
   - `https://www.googleapis.com/auth/spreadsheets`
6. **テストユーザー**の設定画面で、B自身のGoogleアカウントのメールアドレスを追加
7. 最後まで進めて保存

> この時点では「テスト中」ステータスのままでOKです。動作確認が終わったら、本手順書の**7章**で本番公開に切り替えます（切り替えないとrefresh_tokenが7日で失効します）。
>
> `youtube.upload`のようなスコープは審査（デモ動画提出・セキュリティ評価など）が必要になる場合がありますが、**利用者が自分1人、または個人的に知っている少数のユーザーだけ**であれば、Googleの正式審査は不要という例外が公式に定められています。7章の「アプリを公開」ボタンを押すだけで完了します。不特定多数に使わせる用途に転用する場合は、この前提が崩れるため別途審査が必要になります。

### 1-4. OAuthクライアントIDの作成

1. 「APIとサービス」→「認証情報」→「認証情報を作成」→「OAuthクライアントID」
2. アプリケーションの種類：**「デスクトップアプリ」**
3. 名前を入力（例：`local-setup`）→「作成」
4. 表示された **クライアントID** と **クライアントシークレット** を控える（後で使います）。「JSONをダウンロード」しておくと確実です

## 2. ローカルで一度だけ認可してrefresh_tokenを取得

この章の作業はローカルで行います．

### 2-1. Pythonライブラリのインストール

PCにPython 3が入っていれば、ターミナル（コマンドプロンプト）で：

```bash
pip install google-auth-oauthlib google-api-python-client
```

### 2-2. ダウンロードしたクライアントJSONを配置

1-4でダウンロードしたJSONファイルを、作業用フォルダに `client_secret.json` という名前で置く。

### 2-3. トークン取得スクリプトを実行

以下のスクリプトを `get_refresh_token.py` として同じフォルダに保存：

```python
from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = [
    'https://www.googleapis.com/auth/youtube.upload',
    'https://www.googleapis.com/auth/youtube',
    'https://www.googleapis.com/auth/drive.readonly',
    'https://www.googleapis.com/auth/spreadsheets'
]

flow = InstalledAppFlow.from_client_secrets_file('client_secret.json', SCOPES)
creds = flow.run_local_server(port=0)

print("=" * 50)
print("CLIENT_ID:", creds.client_id)
print("CLIENT_SECRET:", creds.client_secret)
print("REFRESH_TOKEN:", creds.refresh_token)
print("=" * 50)
```

実行：

```bash
python get_refresh_token.py
```

- ブラウザが自動で開き、Googleのログイン画面が出ます。**Bのアカウント**でログインしてください
- 「このアプリは確認されていません」という警告が出たら「詳細」→「（アプリ名）に移動」→「許可」
- ターミナルに `CLIENT_ID` / `CLIENT_SECRET` / `REFRESH_TOKEN` の3つの値が表示されるので、**メモしてください**（この画面を閉じると`REFRESH_TOKEN`は二度と表示されません。失敗したらこの2章をやり直せば再取得できます）


## 3. Aのフォルダとシートの共有設定

同一アカウントで運用する場合、このセクションはすべて不要です（自分が所有者のリソースには最初からアクセス権があるため）。

### 3-1. Driveフォルダを共有

1. 動画を入れる用のフォルダをAのDrive上に作成（まだなければ）
2. フォルダを右クリック →「共有」
3. Bのメールアドレスを追加 → 権限は **「閲覧者」**
4. フォルダを開いた状態のURLから、フォルダIDを控える
   例：`https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOp` → `1AbCdEfGhIjKlMnOp` の部分

### 3-2. 管理シートを作成・共有

1. Google Sheetsで新規スプレッドシートを作成
2. シートのタブ名が`Sheet1`になっていることを確認する（日本語環境では既定で`シート1`になっている場合があり、その場合は`upload.py`内の`SHEET_RANGE`の値と一致しないためエラーになります）
3. 1行目（ヘッダー行）に以下を入力：

   | A | B | C | D | E |
   |---|---|---|---|---|
   | filename | drive_file_id | status | video_id | note |

4. 右上の「共有」→ Bのメールアドレスを追加 → 権限は **「編集者」**
5. URLからスプレッドシートIDを控える
   例：`https://docs.google.com/spreadsheets/d/1XyZ.../edit` → `1XyZ...` の部分


## 4. YouTube側の再生リストを確認

投稿先の再生リストのURLから再生リストIDを控えておく。
例：`https://www.youtube.com/playlist?list=PLxxxxxxxx` → `PLxxxxxxxx` の部分


## 5. GitHubリポジトリの準備

### 5-1. リポジトリ作成

1. https://github.com/new
2. リポジトリ名を入力（例：`drive-to-youtube`）
3. **Public** を選択（無料枠を気にせず運用するため。非公開にしたい場合は上記の注意事項を参照）
4. 「Create repository」

### 5-2. ファイルを配置

このリポジトリと同じ構成に配置します

- `upload.py`
- `requirements.txt`
- `.github/workflows/upload.yml`
### 5-3. Secretsの登録

1. リポジトリの「Settings」タブ →「Secrets and variables」→「Actions」
2. 「New repository secret」で以下を1つずつ登録：

| Name | 値 |
|---|---|
| `GOOGLE_CLIENT_ID` | 2章で控えたCLIENT_ID |
| `GOOGLE_CLIENT_SECRET` | 2章で控えたCLIENT_SECRET |
| `GOOGLE_REFRESH_TOKEN` | 2章で控えたREFRESH_TOKEN |
| `DRIVE_SOURCE_FOLDER_ID` | 3-1で控えたフォルダID |
| `SHEET_ID` | 3-2で控えたスプレッドシートID |
| `YOUTUBE_PLAYLIST_ID` | 4で控えた再生リストID |


## 6. 動作確認

1. リポジトリの「Actions」タブを開く
2. 左側にワークフロー名（`Auto Upload to YouTube`）が表示されているはずなのでクリック
3. 右側の「Run workflow」ボタンで手動実行
4. 実行中の行をクリックすると、ログがリアルタイムで見られます
5. 緑のチェックが付けば成功。Aのフォルダに1本テスト動画を置いてから試すと確認しやすいです
6. 失敗した場合は赤い×のログを開き、エラーメッセージを確認（大抵はSecretsの値の入力ミスか、APIが有効化されていないことが原因です）

## 7. 本番公開への切り替え（動作確認が終わったら）

1. Google Cloud Console →「APIとサービス」→「OAuth同意画面」
2. 「公開ステータス」欄の「アプリを公開」をクリック
3. 確認ダイアログが出たら「確認」

これで完了です。以後、`GOOGLE_REFRESH_TOKEN` が7日で失効することはなくなります。


## Tips

- **YouTube APIのクォータ**
   - デフォルトで1日10,000ユニット、動画1本のアップロード＋再生リスト追加で約1,650ユニット消費するため、**1日あたり約6本が上限**
   - 超過時は`quotaExceeded`エラーになり、翌日（太平洋時間の日付変更時）に自動回復します
   - 大量に動画を投入した場合は、数日かけて自動的に消化されます
- **cronの実行タイミングは保証されない**
   - GitHub公式が「高負荷時（特に毎時00分）は遅延することがある」と明言しています
   - 実測でも数時間単位で遅れることがあります
   - 設定した間隔通りに厳密に動くことを前提にしないでください
   - 遅延を減らしたい場合は、cronの時刻をキリの良い分（0, 15, 20, 30, 45分など）からずらすと改善することがあります（例: `cron: '7,27,47 * * * *'`）
- **新規に作成したリポジトリでは、初回のschedule実行が始まるまで数時間かかることがある**
   - GitHub側の内部同期の問題として複数報告されています
   - ActionLogからも分かる通り，commitしてから数時間後に反映されました
- **Driveから元動画を削除してよいタイミング**
   - 管理シートの`status`が`done`になった行のみ、Drive上の元ファイルを削除して構いません
   - 判定はシートの`status`列を正としており、Driveのファイルの有無では判定していません
- **Publicリポジトリでの動作**
   - Publicリポジトリで動作させるとログも公開されます
   - **このリポジトリのコードを改変してデバッグ用のprint文を足す場合、動画IDは出力しないよう注意しましょう** 
   - `upload.py`内の`mask_in_logs()`関数は、動画IDを取得した直後にGitHub側へマスク登録するための保険なので、削除しないことを推奨します。
- **Privateリポジトリでの動作**
   - **Privateリポジトリ** での動作無料枠は月2000minです
   - cronの間隔を短くすれば無料枠内に収まります
   - (現状でも20min間隔で実行されていないですが)
- **Scheduleの失効**
   - **60日間**更新のないPublicリポジトリのスケジュールは無効化されます
   - 再登録するにはActionタブから再設定してください