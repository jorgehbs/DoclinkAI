# HUB OpenAI - Sistema de Processamento de Requisições

## Overview
The HUB OpenAI system is designed to receive and process requests from the Docklinkapp using the OpenAI API, then send the processed responses back via specified endpoints. Its core purpose is to intelligently analyze various forms of content (text, documents, images, audio) and provide AI-generated summaries or analyses, facilitating advanced automation and intelligent interaction within the Docklink ecosystem. This system aims to enhance the capabilities of Docklinkapp by integrating powerful AI processing for diverse data types, streamlining workflows, and improving data interpretation for users.

## User Preferences
I want iterative development.
Ask before making major changes.
I prefer detailed explanations.
Do not make changes to the folder `Z`.
Do not make changes to the file `Y`.

## System Architecture
The system is built with Flask on Python 3.11, utilizing a PostgreSQL database. It employs a **blocking queue architecture** with a dedicated worker thread, optimized for Autoscale deployment. For UI/UX, a simple web dashboard provides monitoring capabilities using HTML/CSS/JavaScript.

### Queue Architecture (Autoscale-Optimized)
- **Blocking Worker**: Uses `queue.Queue()` with blocking `get()` - zero CPU consumption when idle
- **Thread-Safe Tracking**: `queued_ids` Set with Lock prevents duplicates across all enqueue paths
- **Triple-Layer Recovery**:
  1. **Startup Hydration**: Recovers ALL pending/processing jobs with 3x exponential backoff retry
  2. **Lazy Recovery**: Each request triggers background check for stuck jobs (>10 min)
  3. **Autonomous Recovery Loop**: Every 5 min, recovers stuck jobs AND orphaned pending rows
- **Impact**: Reduced from ~43,200 wakes/day (2s polling) to ~288 wakes/day (99.3% reduction)
- **Guarantee**: No jobs lost, maximum 15 min recovery latency

Key features include:
- **Content Reception:** A `/api/receive` endpoint handles incoming requests containing prompts, text, file URLs (single or multiple PDFs, Word documents, images), or audio URLs (single or multiple).
- **File Processing:**
    - **Document Extraction:** PDFs use `pypdf` with automatic OCR fallback via `PyMuPDF` and `Tesseract` for scanned documents. Word documents are processed with `python-docx`.
    - **Image OCR:** Images (PNG, JPG, GIF, BMP, TIFF) are processed using `pytesseract` for text extraction.
    - **Audio Transcription:** `Whisper API` (OpenAI) transcribes audio files (MP3, MP4, WAV, M4A, MPEG, MPGA, WebM).
- **Intelligent Deduplication:** Automatically removes redundant headers, footers, and repeated lines from OCR'd text to optimize token usage for OpenAI.
- **AI Integration:** Processed content is analyzed by `OpenAI API` (GPT-4o and Whisper).
- **Real-time Communication:** `WebSocket API` provides instant status updates (`request_update` events for processing, completion, or errors) back to clients like Docklinkapp, eliminating the need for polling.
- **Callback Mechanism:** Automatically sends AI-generated responses back to the specified `callback_url`.
- **External API (V1):** Authenticated API endpoints for third-party integration, secured with API keys and configurable rate limiting:
    - `/api/v1/summary` - Text summarization with AI analysis
    - `/api/v1/transcribe` - Audio transcription only (Whisper API, no AI analysis)
    - `/api/v1/status/<id>` - Check request status
- **Security:** Includes URL validation, SSRF protection, and size limits for uploaded files (50MB per file, 25MB per audio).
- **Multi-tenancy:** Supports `medicoId` in metadata for routing and data isolation.

## External Dependencies
- **Database:** PostgreSQL
- **AI Services:** OpenAI API (GPT-4o for language processing, Whisper for audio transcription)
- **Python Libraries for File Processing:** `pypdf`, `PyMuPDF` (fitz), `python-docx`, `Pillow`, `pytesseract`
- **OCR Engine:** Tesseract (with support for Portuguese and English)
- **WebSockets:** Flask-SocketIO (for backend), Socket.IO client (for frontend integration)