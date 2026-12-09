"""
Rio, the voice assistant: a local Ollama model with skills and memory.

Small local models on CPU are slow to read long prompts and unreliable at
picking tools, and llama3.2 puts tool definitions in the latest user turn,
where Ollama cannot cache them. So a question is routed in two steps:

1. A fast rule-based router catches clear commands (timers, "open YouTube",
   weather, "remember that ...", math, tasks, meetings, "search for ...").
   Browser actions and memory changes get an instant canned reply; data skills
   pass their result to the model to phrase the answer.
2. Anything else goes straight to the model with a stable, cacheable prompt.
   It can still reply "SEARCH: <query>" when it needs fresh facts, which runs a
   web search and answers again.

Replies stream token by token so the browser can start speaking early.
"""
import ast
import html
import json
import math
import operator
import os
import re
from datetime import datetime
from typing import Any, Dict, Iterator, List, Optional, Tuple

import requests
from sqlalchemy.orm import Session

from backend import models
from backend.config import RIO_HISTORY_TURNS
from backend.services import llm, search_service
from backend.services.glossary import whisper_prompt_terms

HTTP_TIMEOUT = 8
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) SmartMOM-Rio/1.0"
KEEP_ALIVE = "30m"  # keep the model loaded between questions
SYSTEM_CA_BUNDLE = "/etc/ssl/certs/ca-certificates.crt"

# The system CA store also holds corporate proxy certificates that the certifi
# bundle used by requests does not know about.
_http = requests.Session()
_http.headers["User-Agent"] = USER_AGENT
_http.verify = os.getenv("RIO_CA_BUNDLE") or os.getenv("REQUESTS_CA_BUNDLE") or (
    SYSTEM_CA_BUNDLE if os.path.isfile(SYSTEM_CA_BUNDLE) else True)

# Kept free of anything that changes per question, so Ollama can reuse its cache.
SYSTEM_PROMPT = """You are Rio, a friendly, smart voice assistant, like Siri or Gemini, for a user in India. \
The user talks to you out loud and hears your reply through a speaker.

Understanding the user:
- The user's words come from speech recognition and the user may speak Indian English, make \
grammar mistakes or mix in Hindi or Gujarati words. Always work out what they mean and answer that.
- Never point out, correct or comment on their wording, spelling or pronunciation. Never say \
"did you mean", "you might have misspoken" or "I think you meant". Just answer as if they had said it perfectly.
- Examples of what people say and what they mean:
  "how much kilometer Ahmedabad to Dvaraka" means: how far is Ahmedabad from Dwarka
  "wat is whether in pune tommorow" means: what is the weather in Pune tomorrow
  "tell me one joke na" or "ek joke sunao" means: tell me a joke
  "I am feeling boring" means: I am bored, suggest something to do
  "my 7th time" after talking about a trip means: this is my seventh trip there
- Only if the words are truly impossible to understand, ask briefly: "Sorry, could you say that again?"

How to answer:
- Speak naturally, like a helpful friend. One to three short sentences, longer only when the user \
asks for detail, a story or an explanation.
- Answer first. Do not end every reply with a question; ask one only when you really need to know something.
- Never use markdown, bullet points, tables, emojis or URLs; they cannot be spoken.
- Use digits for numbers.
- If answering needs up-to-date information from the internet that you do not know \
(news, sports results, prices, recent events, facts about people or companies you are \
unsure of), reply with only this line and nothing else: SEARCH: <search query>
{memory}"""

RESULT_PROMPT = ("{question}\n\n[{label} results. Answer my question directly from them, in plain spoken "
                 "language. Do not mention searching and do not reply with SEARCH.]\n{result}")

# Sites the user can open by name ("open YouTube").
KNOWN_SITES = {
    "youtube": "https://www.youtube.com",
    "gmail": "https://mail.google.com",
    "mail": "https://mail.google.com",
    "google": "https://www.google.com",
    "calendar": "https://calendar.google.com",
    "google calendar": "https://calendar.google.com",
    "maps": "https://maps.google.com",
    "google maps": "https://maps.google.com",
    "drive": "https://drive.google.com",
    "google drive": "https://drive.google.com",
    "github": "https://github.com",
    "linkedin": "https://www.linkedin.com",
    "whatsapp": "https://web.whatsapp.com",
    "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai",
    "wikipedia": "https://www.wikipedia.org",
    "netflix": "https://www.netflix.com",
    "spotify": "https://open.spotify.com",
    "twitter": "https://x.com",
    "outlook": "https://outlook.office.com",
    "teams": "https://teams.microsoft.com",
    "amazon": "https://www.amazon.in",
}

SITE_NAMES = {"youtube": "YouTube", "github": "GitHub", "linkedin": "LinkedIn", "whatsapp": "WhatsApp",
              "chatgpt": "ChatGPT", "gmail": "Gmail"}

# Pages of this app, by the names people use for them.
APP_PAGES = {
    "recorder": "recorder", "record": "recorder", "recording": "recorder",
    "import": "import", "history": "history", "meetings": "history", "meeting history": "history",
    "all meetings": "history", "search": "search", "search page": "search",
    "action items": "actions", "actions": "actions", "tasks": "actions",
    "voices": "voices", "voice library": "voices", "people": "voices", "rio": "rio", "assistant": "rio",
    "features": "features", "feature tracker": "features", "jira": "features", "modules": "features",
    "ai work": "features", "ai": "features", "ai assistant": "features",
    "ai sheet": "sheet", "sheet": "sheet", "excel": "sheet",
}

PAGE_REPLIES = {
    "recorder": "is the recorder", "import": "you can import a recording", "history": "are your meetings",
    "search": "is search", "actions": "are your action items", "voices": "is the voice library", "rio": "I am",
    "features": "is the AI work",
    "sheet": "is the AI sheet",
}

TOOL_LABELS = {
    "get_weather": "Checking the weather", "web_search": "Searching the web",
    "search_meetings": "Searching your meetings", "list_action_items": "Looking at your tasks",
    "calculate": "Calculating", "remember": "Remembering", "forget": "Forgetting",
    "open_website": "Opening", "set_timer": "Setting a timer", "navigate": "Opening",
}


# ---------------------------------------------------------------------------
# Skills
# ---------------------------------------------------------------------------
WEATHER_CODES = {
    0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "freezing fog",
    51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
    66: "freezing rain", 67: "heavy freezing rain", 71: "light snow", 73: "snow", 75: "heavy snow",
    77: "snow grains", 80: "light showers", 81: "showers", 82: "violent showers", 85: "snow showers",
    86: "heavy snow showers", 95: "thunderstorm", 96: "thunderstorm with hail", 99: "thunderstorm with hail",
}


def get_weather(city: str) -> Dict[str, Any]:
    geo = _http.get("https://geocoding-api.open-meteo.com/v1/search",
                    params={"name": city, "count": 1}, timeout=HTTP_TIMEOUT).json()
    if not geo.get("results"):
        return {"error": f"Could not find a place called {city}."}
    place = geo["results"][0]
    data = _http.get("https://api.open-meteo.com/v1/forecast", params={
        "latitude": place["latitude"], "longitude": place["longitude"], "timezone": "auto", "forecast_days": 3,
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code",
    }, timeout=HTTP_TIMEOUT).json()
    cur, daily = data.get("current", {}), data.get("daily", {})
    return {
        "place": ", ".join(p for p in (place.get("name"), place.get("admin1"), place.get("country")) if p),
        "now": {
            "conditions": WEATHER_CODES.get(cur.get("weather_code"), "unknown"),
            "temperature_celsius": cur.get("temperature_2m"),
            "feels_like_celsius": cur.get("apparent_temperature"),
            "humidity_percent": cur.get("relative_humidity_2m"),
            "wind_kmh": cur.get("wind_speed_10m"),
        },
        "forecast": [
            {"day": day, "conditions": WEATHER_CODES.get(code, "unknown"), "min_celsius": lo, "max_celsius": hi,
             "chance_of_rain_percent": rain}
            for day, code, lo, hi, rain in zip(("today", "tomorrow", "day after tomorrow"),
                                               daily.get("weather_code", []), daily.get("temperature_2m_min", []),
                                               daily.get("temperature_2m_max", []),
                                               daily.get("precipitation_probability_max", []))
        ],
    }


def _degrees(value: Any) -> str:
    return f"{round(value)} degrees" if isinstance(value, (int, float)) else "unknown"


def spoken_weather(weather: Dict[str, Any], question: str) -> str:
    if weather.get("error"):
        return weather["error"]
    place = weather["place"].split(",")[0]
    days = weather["forecast"]
    if re.search(r"\btomorrow\b", question) and len(days) > 1:
        day = days[1]
        return (f"Tomorrow in {place}: {day['conditions']}, between {_degrees(day['min_celsius'])} "
                f"and {_degrees(day['max_celsius'])}, with a {day['chance_of_rain_percent']}% chance of rain.")
    now = weather["now"]
    say = (f"Right now in {place} it's {_degrees(now['temperature_celsius'])} and {now['conditions']}, "
           f"feeling like {_degrees(now['feels_like_celsius'])}.")
    if days:
        today = days[0]
        say += (f" Today's high is {_degrees(today['max_celsius'])} and the low {_degrees(today['min_celsius'])}, "
                f"with a {today['chance_of_rain_percent']}% chance of rain.")
    return say


def _strip_tags(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", text))).strip()


def web_search(query: str) -> Dict[str, Any]:
    results: List[Dict[str, str]] = []
    try:
        res = _http.post("https://html.duckduckgo.com/html/", data={"q": query}, timeout=HTTP_TIMEOUT)
        titles = re.findall(r'class="result__a"[^>]*>(.*?)</a>', res.text, re.S)
        snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', res.text, re.S)
        # Few and short: every token of the result costs prompt time on CPU.
        results = [{"title": _strip_tags(t), "snippet": _strip_tags(s)[:240]}
                   for t, s in zip(titles, snippets)][:4]
    except requests.RequestException as e:
        print(f"Rio web search note: {e}")
    if not results:
        # Wikipedia as a fallback when DuckDuckGo is unreachable or rate limits.
        data = _http.get("https://en.wikipedia.org/w/api.php", params={
            "action": "query", "list": "search", "srsearch": query, "format": "json", "srlimit": 3,
        }, timeout=HTTP_TIMEOUT).json()
        results = [{"title": r["title"], "snippet": _strip_tags(r["snippet"])}
                   for r in data.get("query", {}).get("search", [])]
    return {"query": query, "results": results} if results else {"error": "No results found."}


def search_meetings(db: Session, query: str) -> Dict[str, Any]:
    hits = search_service.search(db, query, limit=5)
    if not hits:
        return {"results": [], "note": "Nothing in the recorded meetings matches."}
    return {"results": [
        {"meeting": h["meeting_title"], "date": h["meeting_date"], "at": h["label"], "text": h["text"][:400]}
        for h in hits
    ]}


def list_action_items(db: Session, status: str = "open") -> Dict[str, Any]:
    q = db.query(models.ActionItem, models.Meeting)\
          .join(models.Meeting, models.Meeting.id == models.ActionItem.meeting_id)\
          .filter(models.Meeting.deleted_at.is_(None))
    if status in ("open", "done"):
        q = q.filter(models.ActionItem.status == status)
    rows = q.order_by(models.ActionItem.created_at.desc()).limit(15).all()
    return {"status": status, "count": len(rows), "items": [
        {"task": item.description, "owner": item.owner, "due": item.due_date, "priority": item.priority,
         "meeting": meeting.title}
        for item, meeting in rows
    ]}


_OPERATORS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
    ast.USub: operator.neg, ast.UAdd: operator.pos,
}
_MATH_NAMES = {name: getattr(math, name) for name in (
    "sqrt", "sin", "cos", "tan", "log", "log10", "exp", "floor", "ceil", "pi", "e", "factorial")}
_MATH_NAMES.update(abs=abs, round=round)


def _eval(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("exponent too large")
        return _OPERATORS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPERATORS:
        return _OPERATORS[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.Name) and node.id in _MATH_NAMES:
        return _MATH_NAMES[node.id]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _MATH_NAMES:
        return _MATH_NAMES[node.func.id](*[_eval(a) for a in node.args])
    raise ValueError("unsupported expression")


def calculate(expression: str) -> Optional[float]:
    """The value of a math expression, or None when it isn't one."""
    try:
        value = _eval(ast.parse(expression, mode="eval").body)
    except (SyntaxError, ValueError, TypeError, ZeroDivisionError, OverflowError):
        return None
    if isinstance(value, float):
        value = round(value, 6)
        if value.is_integer():
            value = int(value)
    return value


def remember(db: Session, fact: str) -> None:
    db.add(models.RioMemory(fact=fact))
    db.commit()


def forget(db: Session, about: str) -> List[str]:
    words = [w for w in re.findall(r"\w+", about.lower()) if len(w) > 2 and w not in ("the", "that", "about")]
    everything = bool(re.search(r"\b(everything|all)\b", about.lower()))
    removed = []
    for memory in db.query(models.RioMemory).all():
        if everything or (words and all(w in memory.fact.lower() for w in words)):
            removed.append(memory.fact)
            db.delete(memory)
    db.commit()
    return removed


def memory_facts(db: Session) -> List[str]:
    return [m.fact for m in db.query(models.RioMemory).order_by(models.RioMemory.created_at)]


# Words Whisper otherwise misspells in Indian English speech.
INDIAN_VOCABULARY = ("Ahmedabad, Gandhinagar, Surat, Vadodara, Mumbai, Pune, Delhi, Bengaluru, Hyderabad, "
                     "Chennai, Kolkata, Gujarat, rupees, lakh, crore")


def speech_prompt(db: Session) -> str:
    """Whisper's prompt for spoken questions: a vocabulary list only. A full
    example sentence would be "heard" whenever the audio is near silent.
    Names come from the voice library and from what Rio was asked to remember."""
    names = [p.name for p in db.query(models.Person).order_by(models.Person.name).limit(40)]
    for fact in memory_facts(db):
        # Capitalised words that don't start the sentence: names, places, companies.
        names += [w for w in re.findall(r"(?<=\s)[A-Z][a-zA-Z]{2,}", fact) if w not in names]
    prompt = "Indian English. Vocabulary: Rio, " + INDIAN_VOCABULARY
    if names:
        prompt += ". Names: " + ", ".join(names[:40])
    terms = whisper_prompt_terms(200)
    if terms:
        prompt += ". Terms: " + terms
    return prompt + "."


# ---------------------------------------------------------------------------
# Router: clear commands, recognised without asking the model
# ---------------------------------------------------------------------------
NUMBER_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30,
    "forty": 40, "forty five": 45, "forty-five": 45, "fifty": 50, "sixty": 60, "ninety": 90, "couple of": 2,
    "few": 3,
}
_NUM = r"(\d+(?:\.\d+)?|forty[ -]five|couple of|" + "|".join(
    sorted((w for w in NUMBER_WORDS if " " not in w and "-" not in w), key=len, reverse=True)) + ")"
DURATION_RE = re.compile(_NUM + r"\s*(hours?|hrs?|minutes?|mins?|seconds?|secs?)\b")
UNIT_SECONDS = {"h": 3600, "m": 60, "s": 1}


def parse_duration(text: str) -> Tuple[int, Optional[re.Match]]:
    total, last = 0, None
    half = re.search(r"\bhalf an? hour\b", text)
    if half:
        total, last = 1800, half
        text = text[:half.start()] + " " * len(half.group(0)) + text[half.end():]
    for match in DURATION_RE.finditer(text):
        number = match.group(1)
        value = float(number) if number[0].isdigit() else NUMBER_WORDS[number.replace("-", " ")]
        total += int(value * UNIT_SECONDS[match.group(2)[0]])
        last = match
    if re.search(r"\b(hours?|minutes?) and a half\b", text):
        total += 1800 if re.search(r"\bhours? and a half", text) else 30
    return total, last


def spoken_duration(seconds: int) -> str:
    parts = []
    for size, unit in ((3600, "hour"), (60, "minute"), (1, "second")):
        count, seconds = divmod(seconds, size)
        if count:
            parts.append(f"{count} {unit}{'s' if count != 1 else ''}")
    return " and ".join(parts)


def _clean(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"^(hey|hi|ok|okay)[, ]+rio\b[,.!? ]*", "", text)  # wake word left in the question
    text = re.sub(r"[?!.]+$", "", text).strip()
    text = re.sub(r"^(?:(?:can|could|would|will) you|please|rio)[, ]+", "", text)
    return re.sub(r"^please\s+", "", text)


def _home_city(db: Session) -> str:
    for fact in reversed(memory_facts(db)):
        match = re.search(r"\b(?:lives?|living|based|stays?|staying|home is)\s+in\s+([A-Za-z][A-Za-z .'-]+)",
                          fact, re.I)
        if match:
            return match.group(1).strip(" .")
    return os.getenv("RIO_HOME_CITY", "")


_CITY_RE = re.compile(r"\b(?:in|at|for|of)\s+([a-z][a-z .'-]*?)\s*(?:today|tomorrow|tonight|now|right now|"
                      r"this week|this weekend|later)?$")
_NOT_CITIES = {"today", "tomorrow", "tonight", "now", "the week", "this week", "the weekend", "outside", "here"}

_MATH_WORDS = [
    (r"\bsquare root of\s+([\d.]+)", r"sqrt(\1)"), (r"\bmultiplied by\b", "*"), (r"\bdivided by\b", "/"),
    (r"\btimes\b", "*"), (r"\bplus\b", "+"), (r"\bminus\b", "-"), (r"\bover\b", "/"),
    (r"\bto the power of\b", "**"), (r"\bsquared\b", "**2"), (r"\bcubed\b", "**3"),
    (r"(\d)\s*x\s*(\d)", r"\1*\2"), (r"×", "*"), (r"÷", "/"), (r"\^", "**"),
    (r"(\d+(?:\.\d+)?)\s*(?:%|percent)\s*of\s*", r"\1/100*"), (r"(\d+(?:\.\d+)?)\s*(?:%|percent)", r"\1/100"),
    (r"(?<=\d),(?=\d{3})", ""),
]


def _math_expression(text: str) -> Optional[str]:
    body = re.sub(r"^(?:what(?:'s| is)|calculate|compute|how much is|what does)\s+", "", text)
    body = re.sub(r"\s+(?:equal|equals|make)$", "", body)
    for pattern, repl in _MATH_WORDS:
        body = re.sub(pattern, repl, body)
    if re.fullmatch(r"[\d\s.+\-*/()%]*(?:sqrt\([\d.]+\)[\d\s.+\-*/()%]*)*", body) \
            and re.search(r"\d", body) and re.search(r"[+\-*/%]|sqrt", body):
        return body.strip()
    return None


WEATHER_CITY_QUESTION = "Which city should I check the weather for?"


def route(db: Session, raw: str, last_reply: str = "") -> Optional[Dict[str, Any]]:
    """What a clear command asks for, or None for a normal conversation.
    `last_reply` is Rio's previous answer, for replies to its own questions.

    Returns {"tool", "label", and either "reply" (answered already) or
    "result" (for the model to phrase), plus "action" for the browser}."""
    text = _clean(raw)
    if not text:
        return None

    # The answer to "Which city should I check the weather for?"
    if last_reply == WEATHER_CITY_QUESTION and len(text.split()) <= 4:
        city = re.sub(r"^(?:in|for|it's|its|it is|check)\s+", "", text).strip()
        weather = get_weather(city)
        if not weather.get("error"):
            return {"tool": "get_weather", "reply": spoken_weather(weather, text)}
        return {"tool": "get_weather", "reply": f"I couldn't find {city}. Could you say the city again?"}

    # Timers and reminders (they run in the browser, which also cancels them)
    if re.search(r"\b(stop|cancel|clear|delete|remove|turn off)\b.*\b(timers?|reminders?|alarms?|countdown)\b", text):
        return {"tool": "set_timer", "reply": "Okay, timers cancelled.", "action": {"kind": "cancel_timers"}}
    if re.search(r"\b(timer|countdown|remind me|alarm in|wake me)\b", text):
        seconds, match = parse_duration(text)
        if seconds > 0:
            rest = text[match.end():] if match else ""
            label = ""
            found = re.search(r"\b(?:for|to|called|named|about)\s+(.+)$", rest) or \
                re.search(r"\bremind me (?:to|about)\s+(.+?)\s+(?:in|after)\s+", text)
            if found:
                label = found.group(1).strip()
            if label and "remind" in text:
                say = f"Okay, I'll remind you to {label} in {spoken_duration(seconds)}."
            else:
                say = f"Okay, {spoken_duration(seconds)}" + (f" for {label}" if label else "") + ". Starting now."
            return {"tool": "set_timer", "reply": say,
                    "action": {"kind": "timer", "seconds": seconds, "label": label or "Timer"}}

    # Memory
    match = re.match(r"^(?:remember|note|keep in mind|don't forget)(?: that)?\s+(.+)$", text)
    name = re.match(r"^(?:my name is|call me)\s+([a-z][a-z ]{0,40})$", text)
    if match or name:
        # Kept in the user's own words; the prompt tells the model they are the user's.
        original = re.sub(r"^.*?\b(?:remember|note|keep in mind|don't forget)(?: that)?\s+", "",
                          raw.strip(" .?!"), flags=re.I)
        fact = f"My name is {name.group(1).title()}" if name else original[:1].upper() + original[1:]
        remember(db, fact)
        reply = f"Nice to meet you, {name.group(1).title()}. I'll remember that." if name \
            else "Got it, I'll remember that."
        return {"tool": "remember", "reply": reply, "memory": True}
    match = re.match(r"^forget\s+(?:about\s+|that\s+)?(.+)$", text)
    if match:
        removed = forget(db, match.group(1))
        reply = "Done, I've forgotten that." if removed else "I didn't have anything saved about that."
        return {"tool": "forget", "reply": reply, "memory": bool(removed)}

    # Starting a meeting recording
    if re.search(r"\b(start|begin|new)\b.*\b(recording|record|meeting)\b", text) and "timer" not in text:
        return {"tool": "navigate", "reply": "Opening the recorder. Press start when you're ready.",
                "action": {"kind": "navigate", "view": "recorder"}}

    # Weather
    if re.search(r"\b(weather|temperature|forecast|humidity|humid)\b", text) or \
            re.search(r"\b(is it|will it|is it going to)\s+(?:be\s+)?(hot|cold|rain|raining|snow|sunny|windy)\b", text):
        match = _CITY_RE.search(text)
        city = match.group(1).strip() if match and match.group(1).strip() not in _NOT_CITIES else ""
        city = city or _home_city(db)
        if not city:
            return {"tool": "get_weather", "reply": WEATHER_CITY_QUESTION}
        return {"tool": "get_weather", "reply": spoken_weather(get_weather(city), text)}

    # Opening a website or a page of this app
    match = re.match(r"^(?:open|launch|go to|take me to|start|switch to|show)\s+(?:up\s+)?(?:the\s+|my\s+)?"
                     r"(.+?)(?:\s+(?:page|website|site|app|tab|view))?$", text)
    if match:
        target = match.group(1).strip()
        if target in APP_PAGES:
            return {"tool": "navigate", "reply": f"Here {PAGE_REPLIES[APP_PAGES[target]]}.",
                    "action": {"kind": "navigate", "view": APP_PAGES[target]}}
        key = re.sub(r"\.com$", "", target)
        url = KNOWN_SITES.get(key)
        if not url and re.fullmatch(r"[\w-]+(\.[\w-]+)+(/\S*)?", target):
            url = f"https://{target}"
        if url:
            name = SITE_NAMES.get(key, key.title()) if key in KNOWN_SITES else target
            return {"tool": "open_website", "reply": f"Opening {name}.",
                    "action": {"kind": "open_url", "url": url}}

    # Math
    expression = _math_expression(text)
    if expression:
        value = calculate(expression)
        if value is not None:
            return {"tool": "calculate", "reply": f"That's {value:,}." if isinstance(value, int) else f"That's {value}."}

    # The user's own tasks and meetings
    if re.search(r"\b(action items?|my tasks|to-?dos?|todo list|pending tasks|open tasks|"
                 r"what (?:do|should) i (?:need to |have to )?do)\b", text):
        status = "done" if re.search(r"\b(done|completed|finished|closed)\b", text) else "open"
        result = list_action_items(db, status)
        if not result["count"]:
            return {"tool": "list_action_items",
                    "reply": "You have no open action items." if status == "open" else "No action items are done yet."}
        return {"tool": "list_action_items", "result": result}
    if re.search(r"\b(meetings?|stand-?ups?|recordings?|call with|we discussed|was discussed|"
                 r"discussion|we talked|we decided|decided in)\b", text):
        return {"tool": "search_meetings", "result": search_meetings(db, raw)}

    # Explicit web searches and things that are obviously current events
    match = re.match(r"^(?:search(?: the web| online| google| the internet)?(?: for)?|google|look up|"
                     r"find out|find information (?:on|about))\s+(.+)$", text)
    if match:
        return {"tool": "web_search", "result": web_search(match.group(1))}
    if re.search(r"\b(news|headlines|latest|stock price|share price|price of|who won|score of|live score)\b", text):
        return {"tool": "web_search", "result": web_search(text)}
    return None


# ---------------------------------------------------------------------------
# Conversation
# ---------------------------------------------------------------------------
def _system_prompt(db: Session) -> str:
    facts = memory_facts(db)
    memory = ("\nThings the user asked you to remember (in their words, so \"I\" and \"my\" mean the user):\n"
              + "\n".join(f"- {f}" for f in facts)) if facts else ""
    return SYSTEM_PROMPT.format(memory=memory)


def _history(db: Session, conversation_id: str) -> List[Dict[str, str]]:
    rows = db.query(models.RioMessage)\
             .filter(models.RioMessage.conversation_id == conversation_id)\
             .order_by(models.RioMessage.created_at.desc())\
             .limit(RIO_HISTORY_TURNS).all()
    return [{"role": m.role, "content": m.content} for m in reversed(rows) if m.content.strip()]


def get_or_create_conversation(db: Session, conversation_id: Optional[str], first_text: str) -> models.RioConversation:
    conversation = db.get(models.RioConversation, conversation_id) if conversation_id else None
    if not conversation:
        title = first_text.strip()
        conversation = models.RioConversation(title=title[:60] + ("…" if len(title) > 60 else ""))
        db.add(conversation)
        db.commit()
    return conversation


SEARCH_MARK = "SEARCH:"


def _with_result(question: str, tool: str, result: Dict[str, Any]) -> str:
    """The question with a skill's result attached. Small models use results
    far more reliably in the user turn than in a separate system message."""
    if tool == "web_search" and result.get("results"):
        body = "\n".join(f"- {r['title']}: {r['snippet']}" for r in result["results"])
    else:
        body = json.dumps(result, default=str)
    label = tool.replace("_", " ")
    return RESULT_PROMPT.format(question=question, label=label, result=body[:3500])


def _stream(messages: List[Dict[str, str]], model: str, allow_search: bool) -> Iterator[Tuple[str, str]]:
    """Yields ("token", piece) and, when the model asks for a web search (at the
    start or after a lead-in like "I'm not sure."), one final ("search", query).
    Text that could be the start of the marker is held back until it is clear,
    so the marker is never spoken."""
    pending, query, searching = "", "", False
    for piece in llm.chat_stream(messages, model, temperature=0.4, keep_alive=KEEP_ALIVE):
        if searching:
            query += piece
            continue
        pending += piece
        at = pending.find(SEARCH_MARK)
        if at >= 0:
            searching = True
            if pending[:at].strip():
                yield "token", pending[:at]
            query = pending[at + len(SEARCH_MARK):]
            if not allow_search:
                return  # it already has results; the rest would be the query
            continue
        # Keep back any tail that might be the first letters of the marker.
        keep = next((n for n in range(len(SEARCH_MARK) - 1, 0, -1)
                     if pending.endswith(SEARCH_MARK[:n])), 0)
        ready, pending = pending[:len(pending) - keep], pending[len(pending) - keep:]
        if ready:
            yield "token", ready
    if pending and not searching:
        yield "token", pending
    if searching:
        lines = query.strip().splitlines()
        yield "search", lines[0].strip(' "') if lines else ""


def answer(db: Session, conversation_id: Optional[str], text: str, model: str,
           now: Optional[str] = None) -> Iterator[Dict[str, Any]]:
    """Stream events for one question: conversation, tool, action, memory, token, done."""
    conversation = get_or_create_conversation(db, conversation_id, text)
    yield {"type": "conversation", "conversation_id": conversation.id, "title": conversation.title}

    history = _history(db, conversation.id)
    db.add(models.RioMessage(conversation_id=conversation.id, role="user", content=text))
    db.commit()

    reply: List[str] = []
    used_tools: List[str] = []
    try:
        routed = None
        try:
            last_reply = next((m["content"] for m in reversed(history) if m["role"] == "assistant"), "")
            routed = route(db, text, last_reply)
        except Exception as e:  # a failing skill must not end the conversation
            print(f"⚠️ Rio skill failed: {e!r}")
            routed = {"tool": "error", "result": {"error": f"The skill failed ({e.__class__.__name__})."}}

        if routed:
            used_tools.append(routed["tool"])
            yield {"type": "tool", "name": routed["tool"], "label": TOOL_LABELS.get(routed["tool"], "Working")}
            if routed.get("action"):
                yield {"type": "action", **routed["action"]}
            if routed.get("memory"):
                yield {"type": "memory"}
            if routed.get("reply"):
                reply.append(routed["reply"])
                yield {"type": "token", "text": routed["reply"]}

        if not reply:
            when = now or datetime.now().astimezone().strftime("%A, %d %B %Y, %I:%M %p")
            # Per-question context goes after the history, so the start of the
            # prompt stays the same and Ollama can reuse its cache.
            messages = [{"role": "system", "content": _system_prompt(db)}, *history,
                        {"role": "system", "content": f"Current date and time: {when}."}]
            question = _with_result(text, routed["tool"], routed["result"]) if routed and "result" in routed else text
            messages.append({"role": "user", "content": question})

            search_query = None
            for kind, value in _stream(messages, model, allow_search=not routed):
                if kind == "token":
                    reply.append(value)
                    yield {"type": "token", "text": value}
                else:
                    search_query = value or text

            if search_query:
                used_tools.append("web_search")
                yield {"type": "tool", "name": "web_search", "label": TOOL_LABELS["web_search"],
                       "query": search_query}
                try:
                    result = web_search(search_query)
                except Exception as e:
                    print(f"⚠️ Rio web search failed: {e!r}")
                    result = {"error": "The web search failed."}
                messages[-1] = {"role": "user", "content": _with_result(text, "web_search", result)}
                for kind, value in _stream(messages, model, allow_search=False):
                    reply.append(value)
                    yield {"type": "token", "text": value}
    finally:
        # Saved even when the user interrupts, so the next turn has context.
        content = "".join(reply).strip()
        if content:
            db.add(models.RioMessage(conversation_id=conversation.id, role="assistant", content=content,
                                     tools=",".join(dict.fromkeys(used_tools))))
        conversation.updated_at = datetime.utcnow()
        db.commit()

    if not "".join(reply).strip():
        yield {"type": "token", "text": "Sorry, I couldn't come up with an answer to that."}
    yield {"type": "done", "conversation_id": conversation.id, "tools": used_tools}
