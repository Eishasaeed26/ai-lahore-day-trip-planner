import csv
import json
import os
from pathlib import Path
from uuid import uuid4

import requests
from dotenv import load_dotenv
from fastapi import FastAPI, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware

load_dotenv(Path(__file__).resolve().parent / ".env")

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

LANGFLOW_URL = os.getenv("LANGFLOW_URL", "http://127.0.0.1:7860").rstrip("/")
FLOW_ID = os.getenv("FLOW_ID", "")
LANGFLOW_API_KEY = os.getenv("LANGFLOW_API_KEY", "")

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "lahore_places.csv"
http_session = requests.Session()


def load_places() -> list[dict]:
    if not DATA_PATH.exists():
        return []
    with DATA_PATH.open(mode="r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def parse_cost(row: dict) -> int:
    raw_cost = row.get("EST_COST_PKR") or row.get("cost") or 0
    try:
        return int(float(raw_cost))
    except (ValueError, TypeError):
        return 0


def parse_duration(row: dict) -> float:
    raw_dur = row.get("AVG_DURATION_HRS") or row.get("duration") or 1.5
    try:
        return float(raw_dur)
    except (ValueError, TypeError):
        return 1.5


def select_places(places: list[dict], preferences: str, budget: int, limit: int = 12) -> list[dict]:
    keywords = {w.strip(".,!?").lower() for w in preferences.split() if len(w) > 3}
    scored: list[tuple[int, dict]] = []

    for row in places:
        cost = parse_cost(row)
        if budget > 0 and cost > budget:
            continue

        haystack = " ".join(str(v) for v in row.values()).lower()
        score = sum(1 for kw in keywords if kw in haystack)
        if "walled" in preferences.lower() and "walled" in haystack:
            score += 3
        scored.append((score, row))

    scored.sort(key=lambda item: item[0], reverse=True)
    top_rows = [row for _, row in scored[:limit]]
    return top_rows if top_rows else places[:limit]


def build_csv_fallback_itinerary(
    places: list[dict],
    preferences: str,
    budget: int,
    reason: str,
) -> dict:
    selected = select_places(places, preferences=preferences, budget=budget, limit=5)

    stops = []
    total_cost = 0
    total_hours = 0.0

    for idx, row in enumerate(selected, start=1):
        cost = parse_cost(row)
        duration = parse_duration(row)

        if budget > 0 and stops and (total_cost + cost) > budget:
            continue

        total_cost += cost
        total_hours += duration

        stops.append({
            "order": idx,
            "name": row.get("NAME") or row.get("name") or f"Stop {idx}",
            "area": row.get("AREA") or row.get("area") or "Lahore",
            "category": row.get("CATEGORY") or row.get("category") or "General",
            "hours": row.get("HOURS") or row.get("hours") or "",
            "duration_hrs": duration,
            "est_cost_pkr": cost,
            "lat": row.get("LAT") or row.get("lat") or "",
            "lon": row.get("LON") or row.get("lon") or "",
            "description": row.get("DESCRIPTION") or row.get("description") or "",
        })

    remaining_budget = max(budget - total_cost, 0) if budget > 0 else 0

    return {
        "source": "csv_fallback",
        "fallback_reason": reason,
        "title": "Lahore Day-Trip Itinerary (Offline CSV Plan)",
        "summary": (
            f"Generated locally from lahore_places.csv for '{preferences}' "
            f"within PKR {budget:,} because the live AI service was unavailable ({reason})."
        ),
        "total_cost_pkr": total_cost,
        "remaining_budget_pkr": remaining_budget,
        "total_duration_hrs": round(total_hours, 1),
        "stops": stops,
    }


def extract_message_text(data: dict) -> str:
    try:
        return data["outputs"][0]["outputs"][0]["results"]["message"]["text"]
    except (KeyError, IndexError, TypeError):
        return json.dumps(data)


@app.post("/plan")
async def plan_trip(
    preferences: str = Form(...),
    budget: int = Form(5000),
    search: bool = Form(False),
):
    all_places = load_places()
    filtered_places = select_places(all_places, preferences=preferences, budget=budget, limit=12)

    if not FLOW_ID:
        if all_places:
            return build_csv_fallback_itinerary(all_places, preferences, budget, "missing_flow_id")
        raise HTTPException(status_code=500, detail="FLOW_ID is missing and lahore_places.csv is empty")

    input_payload = json.dumps({
        "preferences": preferences,
        "budget": budget,
        "search": search,
        "web_search_instruction": (
            "Check live weather/events only if helpful."
            if search
            else "Do NOT call web search tools; use only the provided places."
        ),
        "places": filtered_places,
    })

    url = f"{LANGFLOW_URL}/api/v1/run/{FLOW_ID}?stream=false"
    headers = {"Content-Type": "application/json"}
    if LANGFLOW_API_KEY:
        headers["x-api-key"] = LANGFLOW_API_KEY

    body = {
        "input_value": input_payload,
        "input_type": "chat",
        "output_type": "chat",
        "session_id": f"trip-{uuid4().hex[:8]}",
    }

    try:
        resp = http_session.post(url, headers=headers, json=body, timeout=180)
    except requests.exceptions.Timeout:
        return build_csv_fallback_itinerary(all_places, preferences, budget, "langflow_timeout")
    except requests.exceptions.RequestException:
        return build_csv_fallback_itinerary(all_places, preferences, budget, "langflow_unreachable")

    if resp.status_code == 429:
        return build_csv_fallback_itinerary(all_places, preferences, budget, "gemini_429_quota")

    if resp.status_code >= 500:
        return build_csv_fallback_itinerary(all_places, preferences, budget, f"langflow_{resp.status_code}")

    try:
        resp.raise_for_status()
    except requests.exceptions.HTTPError as exc:
        raise HTTPException(status_code=resp.status_code, detail=f"Langflow error: {exc}")

    result_text = extract_message_text(resp.json()).strip()

    if result_text.startswith("```"):
        lines = [line for line in result_text.splitlines() if not line.strip().startswith("```")]
        result_text = "\n".join(lines).strip()

    try:
        parsed = json.loads(result_text)
        if isinstance(parsed, dict):
            parsed.setdefault("source", "langflow")
            return parsed
        return {"source": "langflow", "itinerary": parsed}
    except json.JSONDecodeError:
        return {"source": "langflow", "itinerary_text": result_text}