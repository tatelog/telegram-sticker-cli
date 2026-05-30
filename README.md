# telegram-sticker-cli

A tiny Python CLI that sends Telegram stickers via the raw Bot API.
Designed to be called from **shells, cron / Task Scheduler, Claude Code hooks,
or LLM agents** that need to emit stickers but don't have `sendSticker`
available in their tool surface.

```
python sticker.py send 1234567890 thinking
python sticker.py send 1234567890 thinking --pack toyoebi
python sticker.py list
python sticker.py refresh
```

## なぜ作ったか

Telegram 公式 MCP / SDK の多くは `reply` / `react` / `edit_message` を提供する
けど、**`sendSticker` は無い**ことが多い。LLM 駆動の bot に「気持ち」を
喋らせるには Bot API 直叩きが手っ取り早い。これはその最小実装。

## なぜ ID が2種類いるか (ハマりポイント)

Telegram のスタンプには2つの識別子がある。

| ID | 性質 | 用途 |
|---|---|---|
| `file_unique_id` | **安定**、永久不変、全マシン共通 | コード/JSONに保存する識別子 |
| `file_id` | **rotate する**、時間経過で失効 | `/sendSticker` の `sticker` 引数 |

→ `file_id` を直接保存すると rotate で全スタンプが死ぬ。`file_unique_id` を
保存して、送信時に **動的に** `getStickerSet` 経由で `file_id` に翻訳する。
このスクリプトはその翻訳結果を `sticker_cache.json` にキャッシュし、
送信失敗時 (rotate) に自動 refresh + retry する。

## 構成

```
sticker.py                   ← 心臓 (API + cache + send/list/refresh)
sticker_packs.example.json   ← テンプレ (実値は伏字)
sticker_packs.json           ← あなたのパックデータ (.gitignored)
sticker_cache.json           ← 自動生成キャッシュ (.gitignored)
```

## セットアップ

### 1. Telegram bot を用意

[@BotFather](https://t.me/BotFather) で `/newbot` してトークンを取得。

トークンの渡し方は **2通り** (どちらでもOK):

#### a. 環境変数 (一番手軽)

```sh
export TELEGRAM_BOT_TOKEN=123456789:AAH…
```

#### b. Secret manager から動的取得 (推奨、本番運用向き)

`sticker_packs.json` に `token_source` ブロックを置けば、任意のシェルコマンドを
実行して stdout を token として使う。お好みの secret manager に繋がる:

```jsonc
// Bitwarden
"token_source": {
  "type": "command",
  "command": "bw get item 'telegram-bot' --field token"
}

// 1Password
"token_source": {
  "type": "command",
  "command": "op read 'op://Personal/telegram-bot/token'"
}

// AWS Secrets Manager
"token_source": {
  "type": "command",
  "command": "aws secretsmanager get-secret-value --secret-id telegram-bot --query SecretString --output text"
}

// gopass
"token_source": {
  "type": "command",
  "command": "gopass show -o telegram/bot/token"
}

// macOS Keychain
"token_source": {
  "type": "command",
  "command": "security find-generic-password -s telegram-bot -w"
}

// 任意のスクリプト
"token_source": {
  "type": "command",
  "command": "./fetch-telegram-token.sh"
}
```

env var が設定されていれば優先される (両方書いてあっても env が勝つ)。
`sticker_packs.example.json` に上記全部の雛形が入ってる。

### 2. スタンプパックを用意

[@Stickers](https://t.me/Stickers) bot で `/newpack` 等。
出来上がったパックの URL `https://t.me/addstickers/<short_name>` から `short_name` を控える。

### 3. `sticker_packs.json` を作る

```sh
cp sticker_packs.example.json sticker_packs.json
```

`sticker_packs.json` の値を埋める。`file_unique_id` の取得は `inspect`
サブコマンドで一発:

```sh
python sticker.py inspect YourPackShortName
```

→ パック内全スタンプの emoji と file_unique_id が順番付きで返る。これを見ながら
「1番目は happy、2番目は sad」みたいに自分でタグ付けして `tags` に入れる。

token は env でも `token_source` でも、どちらが設定されてればOK
(`sticker_packs.json` がまだ無くて token_source が読めなくても、env があれば動く)。

### 4. 送信テスト

```sh
python sticker.py send <chat_id> happy
```

成功すれば `{"ok": true, "message_id": ...}` が返る。

## 統合パターン

これは最小ツール。「いつ叩くか」「どこから叩くか」は呼び出し側の責任。
代表的な統合パターンの**書き方の指針**だけ示す。

### A. Claude Code の hook から発火

`~/.claude/settings.json` に hook を追加して、特定イベントでスタンプを
自動送信できる。例: コンテキスト圧縮イベント (`/compact`) で「うむむ」スタンプ。

```jsonc
{
  "hooks": {
    "PreCompact": [
      {
        "matcher": "manual",
        "hooks": [
          {
            "type": "command",
            "command": "powershell -Command \"$env:TELEGRAM_BOT_TOKEN = (Get-Content path/to/your/.env | Select-String '^TELEGRAM_BOT_TOKEN=' | ForEach-Object { ($_ -split '=', 2)[1].Trim() }); python C:/path/to/sticker.py send <YOUR_CHAT_ID> compacting\"",
            "timeout": 15
          }
        ]
      }
    ]
  }
}
```

ポイント:
- hook は `TELEGRAM_BOT_TOKEN` が無い環境で動くので、**呼び出し側で env 注入**する
  (`.env` ファイルを 1 行 PowerShell でロード)
- `<YOUR_CHAT_ID>` は固定 (自分の Telegram ユーザー ID、[@userinfobot](https://t.me/userinfobot) で取得可)

### B. CLAUDE.md で AI に振る舞いを教える

`tools` を置いただけでは LLM は適切に使わない。`CLAUDE.md` (Claude Code の
プロジェクト指示書) で **いつ使うか・乱用しない頻度・タグの使い分け** を
明文化しておく。例 (抜粋):

```markdown
### Telegram スタンプ送信

会話の中で気持ちが乗る場面で、本文 reply と併用してスタンプを送る。

  python sticker.py send <chat_id> <tag>

使い分けの指針:
- 同意・了解: ok / roger / understood
- 拒否:        no
- 笑う:        laugh / smirk
- 困った:     puzzled / worried

**乱用しない**。短い相槌や気持ちが乗る場面に限定。長文の調査結果と一緒に
毎回貼ると重い。目安は 3〜5 発話に 1 回程度。送るタイミングは text reply
のすぐ後か直前。
```

「ツール作っただけでは賢く使われない、振る舞いルールも別途要る」。
これは LLM agent 開発の一般的な学び。

### C. cron / Task Scheduler から定期発火

```sh
# 毎朝 07:00 に「おはよう」スタンプ
0 7 * * * TELEGRAM_BOT_TOKEN=… python /path/to/sticker.py send <chat_id> morning
```

## ライセンス

MIT
