# Bot tự gửi link Telegram 24/7

Khi có người mới nhắn tin riêng (chữ, emoji, sticker, ảnh...) vào tài khoản
`@manila_xiuche2026`, bot tự gửi lại link `https://t.me/xiuche_gaigoi_manila_05`.

## Chạy trên Render (24/7)

- Runtime: Python
- Gói: Free, region Singapore
- Build: `pip install -r requirements-bot.txt`
- Start: `python bot_tra_link_telegram.py`
- Health check: `/health`

Biến môi trường cần đặt trên Render (không lưu trong repo):

| Biến | Ý nghĩa |
|---|---|
| `TELEGRAM_API_ID` | API ID của tài khoản Telegram |
| `TELEGRAM_API_HASH` | API hash của tài khoản Telegram |
| `TELEGRAM_SESSION` | Session string của `@manila_xiuche2026` (bí mật) |
| `PYTHON_VERSION` | `3.12.6` |

## Lệnh kiểm tra

```bash
python bot_tra_link_telegram.py --selftest
python bot_tra_link_telegram.py --check
python bot_tra_link_telegram.py --xem-da-gui
```

Đổi link muốn gửi: sửa `link` trong `bot_tra_link_config.json`.
