# telegram-sticker

スタンプパックの `file_unique_id` を一覧表示するだけの小さい Python。
Telegram の UI からは取れないけど、`/sendSticker` で送信するときに
紐付けの軸になる ID。

## 使い方

```sh
export TELEGRAM_BOT_TOKEN=<BotFather で取った bot token>
python sticker.py <pack_short_name>
```

`<pack_short_name>` はパック URL の最後の部分:
`https://t.me/addstickers/<short_name>`

出力例:

```
  1  😀  AgADxxxxxxxxxxx1
  2  😂  AgADxxxxxxxxxxx2
  ...
```

これを「1番目は thinking、2番目は laugh」みたいに自分の好きな名前と
マッピングして、あとはお好みの bot/エージェント環境で `/sendSticker` を
叩く。

## なぜこれが要るか

Telegram のスタンプには ID が2種類ある:

- `file_unique_id` — 安定、永久不変。**保存するのはこっち**
- `file_id`        — `/sendSticker` の引数。rotate する

`file_unique_id` を控えておけば、必要なときに `getStickerSet` で
`file_id` を再取得できる。このスクリプトはその第一歩 = ID 一覧の取得を
やる。送信や mapping は読者の既存環境で。

## License

MIT
