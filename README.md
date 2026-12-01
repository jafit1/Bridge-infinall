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
- `INFINALL_COOKIE`: isi header `Cookie` lengkap untuk `app.infinall.ai`.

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

## OpenAI SDK

Arahkan `base_url` ke `http://127.0.0.1:8000/v1`, `api_key` ke `API_KEY` lokal, dan `model` ke `claude-opus-5-5`.

## Batasan

- Token/cookie dapat kedaluwarsa. Respons 401/403 berarti credential harus diperbarui dari sesi login baru.
- Hanya chat teks yang di-bridge. Upload, image generation, connectors, approvals, dan fitur workspace lain tidak diproxy.
- Ini bridge tidak resmi dan bergantung pada kontrak internal situs; perubahan frontend/backend Infinall dapat mengubah format request atau SSE.
- Jangan expose port ke internet tanpa `API_KEY`, TLS, dan access control tambahan.

## Tes

```powershell
python -m unittest -v
```
