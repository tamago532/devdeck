# devdeck

[English](README.md) | **日本語** | [简体中文](README.zh-CN.md)

自宅の Linux サーバーで動く AI コーディング CLI (Claude Code、Codex、Antigravity CLI) を、ブラウザのタブで使うためのツールです。
スマホや PC からプロジェクトを開いて AI に頼み、タブを閉じても AI はサーバーで作業を続けます。終わったときや入力が必要なときはスマホに通知が届きます。

devdeck は本物の CLI を tmux で動かし、その端末をブラウザに表示します。CLI の出力を解析しないので、CLI がアップデートされても壊れません。

## できること

- **プロジェクトをタブで**: 作成・開く・停止・削除。1 プロジェクト = 1 タブ = 1 つの AI。
  スマホ (入力欄、特殊キー、スワイプでスクロール) でも PC (複数タブ、Ctrl+V で画像) でも使えます。
- **3 つの AI ツール**: Claude Code、Codex、Antigravity CLI を自動でインストールし、同じルール
  (`~/.agents/AGENTS.md`)、スキル、MCP サーバー (Context7、Playwright、basic-memory) を共有します。
- **画像とテキスト**: スクリーンショットを AI に添付できます。画面をテキストで表示して、コピーや URL を開くこともできます。
- **GitHub バックアップ**: プロジェクトごとに非公開リポジトリを作り、コミットのたびに自動で push します。
- **デプロイ**: AI に「デプロイして」と頼むと、アプリがサーバー上で専用の Tailscale マシン
  (`https://<アプリ名>.<tailnet>.ts.net`) として動きます。インターネット公開 (Funnel) はあなたが承認したときだけです。
- **長期記憶**: `~/knowledge` は、どの AI も読み書きする Markdown のメモ (Obsidian 形式) です。新しいプロジェクトが過去のプロジェクトから学べます。
- **通知**: ntfy と Discord のどちらか、または両方。設定は管理ページで行います。
- **言語**: English、日本語、简体中文。

## 安全のための仕組み

devdeck は AI に「権限確認なし」でシェルを渡すので、閉じ込めることを前提に作っています。

- **tailnet ([Tailscale](https://tailscale.com)) からしか開けません。** サーバーにもルーターにもポートを開けません。Tailscale のログインに加えて、許可した端末だけが開けます。
- **AI はコンテナ (devbox) の中で動きます。** インターネットには出られますが、**家の LAN、サーバー本体、他のコンテナ、tailnet 上の他のマシンには届きません** (`host/firewall.sh`)。Docker も使えません。
- **デプロイは別のサービスが行います。** Docker の設定はそのサービスが書くので、プロジェクトから privileged やホストのフォルダ、Docker の操作を要求できません。アプリとイメージのビルドも、インターネットにだけ出られるネットワークで動きます。
- **秘密情報は AI の手の届かない場所に置きます。** Tailscale のキー、通知の URL、アプリのシークレットは devbox の外にあります。

それでも「サンドボックスのマシンのシェルを誰かに渡す」のと同じだと考えてください。AI は devbox の中でログインしたアカウント (GitHub、AI サービス) と、インターネット上のものを使えます。

## 必要なもの

- 常時動いている 64 ビットの Linux サーバー (x86_64。arm64 は未確認)。**Docker Engine** と **Compose プラグイン** (`docker compose`)。メモリは最低 4 GB、8 GB 以上推奨。ディスクの空き 20 GB ほど。
- ホストの **iptables** (Ubuntu、Debian、Fedora などには入っています) と、ファイアウォールを一度入れるための sudo。
- **Tailscale** のアカウント (無料プランで OK) と、devdeck を使う端末への Tailscale のインストール。サーバー本体に Tailscale を入れる必要はありません。
- 使う AI ツールのアカウント: Claude (Pro/Max または API)、ChatGPT (Codex 用)、Google (Antigravity)。
- **GitHub** アカウント: すべてのプロジェクトを非公開リポジトリにバックアップするので、`gh auth login` が必要です。
- 任意: ntfy または Discord (通知)。

## インストール

### 1. Tailscale の準備

[Tailscale の管理画面](https://login.tailscale.com/admin) で:

1. **DNS**: **MagicDNS** と **HTTPS Certificates** が有効になっていることを確認します。
2. **Settings → Keys → Generate auth key**: **Reusable** をオンにします。devdeck、管理ページ、デプロイするアプリはすべてこのキーで tailnet に参加します。
   - auth key には期限があります (最長 90 日)。切れると、`.env` に新しいキーを入れて `./devdeck.sh up` するまで新しいアプリのデプロイが失敗します。動いているマシンには影響しません。
   - 任意: キーにタグ (例: `tag:devdeck`。先にアクセス制御の `tagOwners` で定義します) を付けると、マシンが 180 日ごとにログインし直す必要がなくなります。タグを使ってアプリを公開したいときは、`nodeAttrs` でそのタグに `funnel` 属性も付けてください。

### 2. devdeck を取得して setup

```sh
git clone https://github.com/tamago532/devdeck.git
cd devdeck
./devdeck.sh setup
```

`setup` は `.env` を作り、auth key を聞き (入力は表示されません)、`data/` と `config/` フォルダを作ります。root ではなく、`docker` グループに入っている普段のユーザーで実行してください。

### 3. ファイアウォールを入れる

```sh
sudo ./host/firewall.sh install
```

devdeck のコンテナをインターネットだけに閉じ込める、小さな systemd サービスを入れます。気になる場合は先にスクリプトを読んでください。`sudo ./host/firewall.sh remove` で外せます。

### 4. 起動

```sh
./devdeck.sh up
```

初回はイメージをビルドしたあと、devbox の中に AI ツールをインストールするので数分かかります。進み具合と URL は `./devdeck.sh status` で確認できます。

### 5. 端末を許可する

スマホや PC で `https://devdeck.<あなたの tailnet>.ts.net` を開きます。最初は「この端末はまだ許可されていません」と表示され、次のようなコマンドが出ます:

```sh
./devdeck.sh allow 100.101.102.103 my-phone
```

これをサーバーで実行して、ページを再読み込みします。2 台目以降は管理ページ (`https://devdeck-admin.<あなたの tailnet>.ts.net`) からワンクリックで許可できます。

### 6. AI ツールと GitHub にログイン

devdeck で **ホーム端末** (devbox のふつうのシェル) を開き、必要なものを実行します:

```sh
claude                     # Claude Code: 表示されるリンクからログイン
codex login --device-auth  # Codex: コードでログイン (ブラウザ方式はサーバーでは使えません)
agy                        # Antigravity CLI
gh auth login              # GitHub (必須): これが済むとプロジェクトを作れます
mcp-keys                   # 任意: AI が使う Tavily (Web 検索) / Snyk のキー (入力は表示されません)
```

あとはホーム画面で最初のプロジェクトを作ります。AI は計画モードで始まり、何を作りたいかを質問して、何かを書く前に計画を提案します。

### 7. 通知 (任意)

管理ページで **ntfy** のトピック URL (例: `https://ntfy.sh/<長くてランダムな名前>`。ntfy アプリで同じトピックを購読します) と、**Discord の Webhook** (チャンネルの設定 → 連携サービス → ウェブフック) のどちらか、または両方を設定して **テスト送信** を押します。AI が作業を終えたときや入力を待っているとき、デプロイ・承認・ビルドのときに通知が届きます。通知をタップするとそのプロジェクトが開きます。

## ふだんの使い方

| | |
|---|---|
| 新しいプロジェクト | ホーム画面 → 名前と AI → **作成して開く** |
| AI に頼む | 端末に入力 (PC)、または入力欄 (スマホ) |
| 画像を添付 | **画像** ボタン、Ctrl+V、ドラッグ&ドロップ (PC) |
| テキストをコピー / URL を開く | **テキスト** で画面をテキスト表示 |
| アプリを動かす | AI にデプロイを頼む。URL や停止・起動・削除は **デプロイ済み** から |
| アプリを公開 | AI が `funnel: true` にし、あなたが管理ページで承認 |
| ビルド成果物 (apk、exe など) | AI が `publish-build` を実行。サーバーの `data/builds/<プロジェクト>/` に置かれます |
| dev server の確認 | tailnet 上の端末から `http://devdeck:<ポート>` |

共有メモは `~/knowledge` (サーバー上では `data/home/knowledge`) にあります。必要なら Syncthing などで PC やスマホの Obsidian と同期できます。`~/.agents/AGENTS.md` を編集して、自分のことやルールを AI に伝えましょう。Agent Skills は `~/.agents/skills/` に置きます。

## コマンド

```text
./devdeck.sh setup              .env とフォルダを作る
./devdeck.sh up                 ビルドして起動
./devdeck.sh down               停止 (デプロイしたアプリは動いたまま)
./devdeck.sh status             コンテナ、セットアップの進み具合、URL
./devdeck.sh allow <ip> [名前]  端末を許可          ./devdeck.sh disallow <ip>
./devdeck.sh devices            許可した端末の一覧
./devdeck.sh logs [サービス]    ログを表示 (devbox、deployer、devdeck-ts、admin-ts)
./devdeck.sh shell              devbox のシェル
./devdeck.sh update             git pull、再ビルド、再起動
./devdeck.sh upgrade-ai         AI CLI を最新版に入れ直す
```

## サーバー上のファイル

```text
.env                 設定と Tailscale のキー (人に見せないこと)
config/notify.json   通知の設定 (管理ページが書きます)
config/devbox/allowed-devices
data/home/           devbox のホームフォルダ: プロジェクト、knowledge、AI のログインと設定
data/apps/<アプリ>/  デプロイしたアプリの構成、data/、secrets.env
data/builds/         publish-build で渡されたファイル
data/ts/             devdeck と管理ページの Tailscale の状態
```

`data/` をバックアップしてください (少なくとも `data/home/knowledge`、`data/apps/*/data`、プロジェクトの未 push の作業)。

## 困ったとき

- **ページが開かない**: 端末は tailnet につながっていますか？ `./devdeck.sh logs devdeck-ts` でマシンがログインできたか確認します。MagicDNS と HTTPS 証明書が有効かも確認してください。
- **「この端末はまだ許可されていません」**: ページに出ているコマンドをサーバーで実行します。
- **AI ツールが入っていない**: ホーム画面にセットアップの進み具合が出ます。エラーは `./devdeck.sh logs devbox` で確認し、`./devdeck.sh upgrade-ai` でやり直せます。
- **デプロイが認証エラーで失敗する**: `.env` の auth key の期限が切れている可能性があります。新しいキーを作って `.env` に入れ、`./devdeck.sh up` を実行します。
- **ネットワークが家の LAN とぶつかる**: `.env` のサブネットを変えて、`sudo ./host/firewall.sh install` と `./devdeck.sh up` をもう一度実行します。
- **アプリを削除したあと**は、不要なら Tailscale の管理画面からそのマシンも削除してください。

## ライセンス

GPL-3.0-or-later。[LICENSE](LICENSE) を参照してください。同梱の xterm.js (`devbox/app/static/vendor/`) は MIT ライセンスです。

devdeck は Anthropic、OpenAI、Google、Tailscale とは関係ありません。
