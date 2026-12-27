# Bot trả lời tin nhắn Telegram 24/7

Khi có người nhắn tin riêng (chữ, emoji, sticker, ảnh...) vào một trong hai tài khoản
`@manila_xiuche2026` hoặc `@xiuche_gaigoi2025`, bot tự động:

- Người thường: gửi lại link `https://t.me/xiuche_gaigoi_manila_05`.
- Nhân viên (username có trong tab `update_attendance` của Google Sheet master):
  gửi tin yêu cầu cập nhật `@update_available_everyhour_bot`.
- `@Lu3927`: **không gửi bất kì tin nhắn nào** (cấm tuyệt đối).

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
| `TELEGRAM_SESSION_2` | Session string của `@xiuche_gaigoi2025` (bí mật) |
| `GOOGLE_CREDENTIALS` | Chuỗi JSON Service Account đọc Sheet nhân viên (bí mật) |
| `PYTHON_VERSION` | `3.12.6` |

Nếu thiếu `GOOGLE_CREDENTIALS`, bot dùng tệp đệm `bot_tra_link_nhan_vien.json`.

## Lệnh kiểm tra

```bash
python bot_tra_link_telegram.py --selftest
python bot_tra_link_telegram.py --check
python bot_tra_link_telegram.py --cap-nhat-nhan-vien
python bot_tra_link_telegram.py --xem-da-gui
```

Đổi link muốn gửi: sửa `link` trong `bot_tra_link_config.json`.
