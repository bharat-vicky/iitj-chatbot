# 🎓 IIT Jammu AI Assistant — VectorlessRAG Chatbot

A production-grade, multilingual AI chatbot for IIT Jammu, built using the **PageIndex VectorlessRAG** approach with **Google Gemini** as the LLM backend. No paid vector databases. No OpenAI. 100% free-to-host.

---

## 🏗️ Architecture Overview

```
┌─────────────────────────────────────────────────────────┐
│                    FRONTEND (Clone Site)                 │
│  React + Vite  ·  IIT Jammu Clone  ·  Floating Chatbot  │
└───────────────────────┬─────────────────────────────────┘
                        │ REST API
┌───────────────────────▼─────────────────────────────────┐
│              BACKEND (FastAPI + Python)                  │
│  ┌─────────────────────────────────────────────────┐    │
│  │           VectorlessRAG Engine                  │    │
│  │  PageIndex Tree → Gemini Tree-Search Reasoning  │    │
│  └────────────────┬────────────────────────────────┘    │
│                   │                                      │
│  ┌────────────────▼───────────────┐                     │
│  │    JSON Knowledge Store        │                     │
│  │  data/processed/iitj_index.json│                     │
│  └────────────────────────────────┘                     │
└─────────────────────────────────────────────────────────┘
                        │
┌───────────────────────▼─────────────────────────────────┐
│             SCRAPER (One-Time / Scheduled)               │
│   crawl4ai + BeautifulSoup  →  Markdown  →  PageIndex   │
└─────────────────────────────────────────────────────────┘
```

---

## 📁 Project Structure

```
iitj-chatbot/
├── backend/
│   ├── main.py              # FastAPI app entry point
│   ├── rag_engine.py        # VectorlessRAG core (PageIndex approach)
│   ├── gemini_client.py     # Gemini API wrapper
│   ├── language_handler.py  # Multilingual detect/translate
│   ├── models.py            # Pydantic request/response models
│   └── requirements.txt     # Python dependencies
├── scraper/
│   ├── crawler.py           # Main IIT Jammu site crawler
│   ├── indexer.py           # PageIndex-style tree builder
│   ├── pdf_extractor.py     # PDF content extraction
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── App.jsx
│   │   ├── components/
│   │   │   ├── ChatBot.jsx  # Floating chatbot widget
│   │   │   ├── ChatWindow.jsx
│   │   │   └── IITJClone/   # Website clone components
│   │   └── main.jsx
│   ├── public/
│   └── package.json
├── data/
│   ├── raw/                 # Raw scraped markdown files
│   └── processed/           # Processed PageIndex JSON trees
├── docker/
│   ├── Dockerfile.backend
│   └── Dockerfile.frontend
├── docker-compose.yml
├── .env.example
└── README.md
```

---

## 🚀 Quick Start

### 1. Clone & Configure

```bash
git clone <your-repo>
cd iitj-chatbot
cp .env.example .env
# Edit .env and add your GEMINI_API_KEY
```

### 2. Scrape & Index (one-time)

```bash
cd scraper
pip install -r requirements.txt
python crawler.py        # Crawls iitjammu.ac.in → data/raw/
python indexer.py        # Builds PageIndex tree → data/processed/
```

### 3. Run Backend

```bash
cd backend
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

### 4. Run Frontend

```bash
cd frontend
npm install
npm run dev
```

---

## 🌍 Multilingual Support

Users can chat in any language. The system:

1. Auto-detects the input language using `langdetect`
2. Processes the query in English internally
3. Responds in the **same language** the user wrote in
4. Supports: Hindi, English, Urdu, Kashmiri, and 50+ more languages

---

## 🆓 Free Hosting Guide

### Option 1: Render.com (Recommended)

- **Backend**: Render Web Service (Free tier — 512MB RAM)
- **Frontend**: Render Static Site (Free — unlimited)
- Steps:
  1. Push to GitHub
  2. Connect Render → Select repo → Deploy backend as Web Service
  3. Deploy frontend as Static Site
  4. Add env vars in Render dashboard

### Option 2: Railway.app

- Free $5/month credit
- One-click Docker deploy
- `railway up` from project root

### Option 3: Hugging Face Spaces

- Free GPU/CPU inference
- Deploy backend as Gradio or FastAPI Space
- Deploy frontend on Vercel (free)

### Option 4: Self-host on Oracle Free Tier

- Oracle Cloud Always Free: 4 OCPUs, 24GB RAM VM
- Perfect for running everything together

---

## 🔑 Environment Variables

See `.env.example` for all required variables.

Key ones:

- `GEMINI_API_KEY` — Get free at https://aistudio.google.com/apikey
- `GEMINI_MODEL` — Default: `gemini-2.5-flash` (free tier: 1500 req/day)

---

## 📊 VectorlessRAG Approach

This project implements the **PageIndex** philosophy:

1. **No vector database** — Knowledge is stored as a hierarchical JSON tree
2. **Tree-search retrieval** — Gemini navigates the tree using reasoning
3. **No chunking artifacts** — Content follows natural document structure
4. **Multi-step reasoning** — Gemini drills from root → section → subsection

This gives better accuracy on specific factual queries (fees, eligibility, contacts) compared to standard vector RAG.

---

## ⚠️ Legal Note

This project is built for **educational/demo purposes only**. The clone site mimics IIT Jammu's design to demonstrate the chatbot. All content belongs to IIT Jammu. This is not an official product of IIT Jammu.
