# Infinall OpenAI Bridge

Bridge lokal yang mengubah chat web `app.infinall.ai` menjadi endpoint OpenAI-compatible.

Reverse engineering mengikuti workflow [reverse-api-engineer](https://github.com/kalil0321/reverse-api-engineer): bundle ChatShell situs menunjukkan dua request berikut.

1. `POST /api/v1/chat/api/chat` dengan form-data memulai chat dan mengembalikan `run_id`.
2. `GET /api/v1/chat/api/runs/{run_id}/events?after=0` mengembalikan SSE; delta jawaban berupa string dan event JSON dipakai untuk status/error/selesai.

## Setup

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Isi `.env` memakai salah satu credential:

- `INFINALL_ACCESS_TOKEN`: access token dari sesi browser yang sedang login; atau
- `INFINALL_COOKIE`: cukup `refresh_token=...` dari sesi login. Bridge otomatis menukarnya menjadi access token melalui `POST /api/v1/auth/refresh`, termasuk saat access token kedaluwarsa.

Jangan commit `.env` atau token asli. `API_KEY` adalah password terpisah untuk bridge lokal. Server membaca `.env` otomatis saat start:

```powershell
python server.py
```

Server default hanya listen di `127.0.0.1:8000`.

## Pakai

Health check:

```powershell
curl.exe http://127.0.0.1:8000/health
```

Non-streaming, OpenAI-compatible:

```powershell
curl.exe http://127.0.0.1:8000/v1/chat/completions `
  -H "Authorization: Bearer change-this-local-password" `
  -H "Content-Type: application/json" `
  -d '{\"model\":\"claude-opus-5-5\",\"messages\":[{\"role\":\"user\",\"content\":\"Jawab singkat: apa itu API?\"}]}'
```

Streaming:

```powershell
curl.exe -N http://127.0.0.1:8000/v1/chat/completions `
  -H "Authorization: Bearer change-this-local-password" `
  -H "Content-Type: application/json" `
  -d '{\"model\":\"claude-opus-5-5\",\"stream\":true,\"messages\":[{\"role\":\"user\",\"content\":\"Jawab singkat: apa itu API?\"}]}'
```

Untuk melanjutkan conversation tertentu, tambahkan `"conversation_id":"conversation-..."`. Jika dihilangkan, bridge membuat UUID baru. Metadata `conversation_id` dan `run_id` disertakan pada respons non-streaming dan event pertama streaming.

## Tool calling

Request `tools` memakai format function calling OpenAI. Bridge menyisipkan schema tool ke prompt, meminta model membalas blok `<tool_call>`, lalu mengubahnya menjadi `tool_calls` standar OpenAI. OpenCode mengeksekusi tool tersebut secara lokal dan mengirim hasilnya sebagai pesan `role: tool` pada request berikutnya.

`tool_choice: "none"` didukung. Tool yang tidak ada di schema diabaikan. Streaming ditahan sampai run selesai agar tool calls dapat diparse utuh.

## OpenAI SDK

Arahkan `base_url` ke `http://127.0.0.1:8000/v1`, `api_key` ke `API_KEY` lokal, dan `model` ke `claude-opus-5-5`.

## Batasan

- Access token disimpan di memory dan dipakai ulang selama 12 menit; refresh token ditukar otomatis, termasuk rotasi cookie dari server. Token/cookie dapat kedaluwarsa atau direvoke. Respons 401/403 setelah refresh berarti credential harus diperbarui dari sesi login baru.
- Hanya chat teks yang di-bridge. Upload, image generation, connectors, approvals, dan fitur workspace lain tidak diproxy.
- Ini bridge tidak resmi dan bergantung pada kontrak internal situs; perubahan frontend/backend Infinall dapat mengubah format request atau SSE.
- Jangan expose port ke internet tanpa `API_KEY`, TLS, dan access control tambahan.

## Tes

```powershell
python -m unittest -v
```
