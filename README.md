# AI Lahore Day-Trip Planner

A FastAPI + Langflow + Leaflet web application that builds day-trip itineraries for Lahore using grounded local place data (`lahore_places.csv`), trip constraints (`trip_rules.txt`), and an automatic CSV fallback when LLM calls hit quota (`429`), timeout, or gateway errors.

## Architecture & Reliability
- **Backend (`main.py`)**: FastAPI `/plan` endpoint with CSV pre-filtering, `requests.Session()` connection reuse, timeout handling, defensive cost/duration parsing, and graceful degradation to `csv_fallback`.
- **Langflow Agent**: Uses Gemini models with redundant web/URL tools disconnected for faster, lower-token responses.
- **Frontend (`index.html`)**: Renders Trip Overview (estimated cost and sightseeing time), Day-Trip Timeline, and a Leaflet route map.
- **Data & Rules**: `lahore_places.csv` and `trip_rules.txt` provide grounded RAG context and source attribution.

## Setup & Run Locally
1. Create a virtual environment and install dependencies:
   ```bash
   pip install -r requirements.txt
