from __future__ import annotations

import json
import os
import random
import re
import statistics
import sqlite3
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import urllib.error
import urllib.parse
import urllib.request
import asyncio
from contextvars import ContextVar
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("DELLIVERY_DB", ROOT / "dellivery.sqlite3"))
TMS_BASE_URL = os.getenv("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net").rstrip("/")
DEFAULT_TMS_KEY = os.getenv("TMS_API_KEY", "")
EVAL_ENABLED = os.getenv("ENABLE_EVAL_HOOKS", "false").lower() in {"1", "true", "yes"}
IST = ZoneInfo("Asia/Kolkata")
app = FastAPI(title="Dellivery Rescue", version="1.0.0")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
TMS_KEYS: dict[str, str] = {}
TMS_OVERRIDES: dict[str, Any] = {}
WRITE_LOCKS: dict[str, threading.Lock] = {}
WRITE_LOCKS_GUARD = threading.Lock()
POLL_STATE_LOCK = threading.Lock()
POLL_STATE = {"status":"idle", "seen":0, "created":0, "started_at":None, "finished_at":None, "error":None}


def env_float(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.getenv(name, str(default))))
    except ValueError:
        return default


OUTBOUND_MESSAGE_COST_INR = env_float("OUTBOUND_MESSAGE_COST_INR", 0.35)
AUTOMATION_COST_PER_CONVERSATION_INR = env_float("AUTOMATION_COST_PER_CONVERSATION_INR", 0.10)
COST_THRESHOLD_INR = env_float("COST_THRESHOLD_INR", 10.0)
FIXTURE_PATH = Path(os.getenv("SAMPLE_CONVERSATIONS_PATH", ROOT / "upload" / "sample_conversations.jsonl"))
POLL_INTERVAL_SECONDS = max(30, int(os.getenv("POLL_INTERVAL_SECONDS", "300")))
AUTO_POLL_ENABLED = os.getenv("AUTO_POLL_ENABLED", "true" if DEFAULT_TMS_KEY else "false").lower() in {"1", "true", "yes"}

LANGS = {
    "en": "English", "hi": "Hindi", "hinglish": "Hinglish", "ta": "Tamil"
}
TEXT = {
    "en": {
        "start": "Hi! We’re contacting you about your {brand} delivery ({awb}). The courier reported: {reason}. Would you like to choose a new delivery time, update the address, or switch to prepaid?",
        "ask_slot": "Which day (today to the next 3 days) and slot works: morning, afternoon, or evening?",
        "confirm_slot": "I have {day}, {slot}. Shall I schedule that delivery attempt? Reply YES to confirm.",
        "ask_address": "Please send the corrected house/building and street, a nearby landmark, and the 6-digit pincode.",
        "confirm_address": "Please confirm this address: {line1}, near {landmark}, {city} {pincode}. Reply YES to update it.",
        "confirm_prepaid": "I can switch this order to prepaid. The TMS will provide the payment flow. Shall I switch it? Reply YES to confirm.",
        "confirm_rto": "I understand you don’t want this shipment. Shall I mark it for return? Reply YES to confirm.",
        "done_slot": "Confirmed. Your delivery reattempt is scheduled for {day}, {slot}.",
        "done_address": "Confirmed. I’ve updated the delivery address.",
        "done_prepaid": "Confirmed. I’ve switched the order to prepaid. Please follow the payment instructions from the seller.",
        "refusal": "Understood. I’ll let the delivery team know and close this request. Take care.",
        "rto": "Understood. I’ll mark this shipment for return and close the request.",
        "optout": "You’re opted out and won’t receive further messages from this service.",
        "abuse": "I’m sorry this has been frustrating. I’ll close this chat and let the delivery team know. Take care.",
        "redirect": "I can help with a delivery time, address correction, prepaid switch, or return request. Which would you prefer?",
        "no_promise": "I can’t promise a refund or discount. I can help arrange another delivery attempt, correct the address, or record a return request.",
        "handoff": "I’ve sent this to our delivery team for a person to review. They’ll take it from here.",
        "reminder": "A quick reminder about your delivery. Reply with a new slot, address correction, or prepaid preference. If you need help, our delivery team can take over.",
        "pincode": "That pincode isn’t serviceable for this shipment. Please send a serviceable pincode, or I can pass this to the delivery team.",
        "generic": "Sorry, I didn’t get that. You can tell me a delivery day and slot, correct the address, switch to prepaid, or ask for a person."
    },
    "hinglish": {
        "start": "Hi! Aapke {brand} order ({awb}) ki delivery nahi ho paayi: {reason}. Naya delivery slot, address update, ya prepaid karwana chahenge?",
        "ask_slot": "Kaunsa din (aaj se agle 3 din mein) aur slot theek rahega: morning, afternoon, ya evening?",
        "confirm_slot": "Main {day}, {slot} schedule kar raha/rahi hoon. Confirm karne ke liye YES reply karein.",
        "ask_address": "Sahi house/building aur street, paas ka landmark, aur 6 digit pincode bhej dijiye.",
        "confirm_address": "Address confirm karein: {line1}, {landmark} ke paas, {city} {pincode}. Update ke liye YES bhejein.",
        "confirm_prepaid": "Order prepaid kar sakte hain. Payment ka flow TMS bhejega. Confirm karne ke liye YES bhejein.",
        "confirm_rto": "Aap yeh shipment nahi chahte, samajh gaya/gayi. Kya ise return ke liye mark kar doon? Confirm karne ke liye YES bhejein.",
        "done_slot": "Confirm ho gaya. Delivery {day}, {slot} ke liye schedule hai.", "done_address": "Confirm ho gaya. Address update kar diya hai.",
        "done_prepaid": "Confirm ho gaya. Order prepaid kar diya hai. Seller ke payment instructions follow karein.",
        "refusal": "Theek hai, main delivery team ko bata deta/deti hoon. Take care.", "rto": "Theek hai, shipment return ke liye mark kar raha/rahi hoon.",
        "optout": "Aap opt out ho gaye hain. Ab is service se messages nahi aayenge.", "abuse": "Sorry aapko dikkat hui. Main chat close karke team ko bata raha/rahi hoon.",
        "redirect": "Main delivery slot, address, prepaid, ya return mein help kar sakta/sakti hoon. Kya chahiye?",
        "no_promise": "Main refund ya discount promise nahi kar sakta/sakti. Delivery attempt, address update, ya return mein help kar sakta/sakti hoon.",
        "handoff": "Maine yeh delivery team ko bhej diya hai. Ab woh aapse help karenge.", "reminder": "Delivery ke liye ek reminder. Slot, address update, ya prepaid batayein. Team se baat karni ho to bata dein.",
        "pincode": "Yeh pincode serviceable nahi hai. Sahi pincode bhejein, ya main team ko forward kar doon?", "generic": "Samajh nahi aaya. Slot, address update, prepaid, ya team se baat karne ke liye batayein."
    },
    "hi": {
        "start": "नमस्ते! आपके {brand} ऑर्डर ({awb}) की डिलीवरी नहीं हो पाई: {reason}। क्या आप नया समय, पता अपडेट करना, या प्रीपेड करना चाहेंगे?",
        "ask_slot": "आज से अगले 3 दिनों में कौन सा दिन और समय ठीक रहेगा: सुबह, दोपहर या शाम?",
        "confirm_slot": "मैं {day}, {slot} के लिए डिलीवरी तय करूँ? पुष्टि के लिए YES लिखें।",
        "ask_address": "सही घर/बिल्डिंग और सड़क, पास का लैंडमार्क और 6 अंकों का पिनकोड भेजें।",
        "confirm_address": "पता की पुष्टि करें: {line1}, {landmark} के पास, {city} {pincode}। अपडेट के लिए YES लिखें।",
        "confirm_prepaid": "मैं ऑर्डर को प्रीपेड कर सकता हूँ। भुगतान की जानकारी TMS भेजेगा। पुष्टि के लिए YES लिखें।",
        "confirm_rto": "समझ गया कि आप यह शिपमेंट नहीं चाहते। क्या इसे वापसी के लिए दर्ज करूँ? पुष्टि के लिए YES लिखें।",
        "done_slot": "पुष्टि हो गई। डिलीवरी {day}, {slot} के लिए तय है।", "done_address": "पुष्टि हो गई। पता अपडेट कर दिया है।",
        "done_prepaid": "पुष्टि हो गई। ऑर्डर प्रीपेड कर दिया है। विक्रेता के भुगतान निर्देश देखें।", "refusal": "समझ गया। मैं डिलीवरी टीम को बता दूँगा। धन्यवाद।",
        "rto": "समझ गया। मैं इस शिपमेंट को वापस भेजने के लिए दर्ज कर रहा हूँ।", "optout": "आपने संदेश बंद करने का विकल्प चुना है। अब इस सेवा से संदेश नहीं आएँगे।",
        "abuse": "आपको परेशानी हुई, इसके लिए खेद है। मैं चैट बंद करके टीम को बता रहा हूँ।", "redirect": "मैं समय, पता, प्रीपेड या वापसी में मदद कर सकता हूँ। आप क्या चाहेंगे?",
        "no_promise": "मैं रिफंड या छूट का वादा नहीं कर सकता। मैं नई डिलीवरी, पता अपडेट या वापसी में मदद कर सकता हूँ।",
        "handoff": "मैंने यह अनुरोध डिलीवरी टीम को भेज दिया है। वे आगे मदद करेंगे।", "reminder": "डिलीवरी के बारे में एक रिमाइंडर। नया समय, पता अपडेट या प्रीपेड बताएं।",
        "pincode": "यह पिनकोड सेवा योग्य नहीं है। कृपया दूसरा पिनकोड भेजें या टीम से मदद लें।", "generic": "समझ नहीं पाया। समय, पता अपडेट, प्रीपेड या टीम से बात करने के लिए बताएं।"
    },
    "ta": {
        "start": "வணக்கம்! உங்கள் {brand} ஆர்டர் ({awb}) டெலிவரி ஆகவில்லை: {reason}. புதிய நேரம், முகவரி மாற்றம் அல்லது முன்பணம் செலுத்த விரும்புகிறீர்களா?",
        "ask_slot": "இன்று முதல் அடுத்த 3 நாட்களில் எந்த நாள், எந்த நேரம் சரி: காலை, மதியம் அல்லது மாலை?",
        "confirm_slot": "{day}, {slot} அன்று டெலிவரி முயற்சியை திட்டமிடலாமா? உறுதிப்படுத்த YES என பதிலளிக்கவும்.",
        "ask_address": "சரியான வீடு/கட்டிடம், தெரு, அருகிலுள்ள அடையாளம் மற்றும் 6 இலக்க பின்கோடை அனுப்பவும்.",
        "confirm_address": "இந்த முகவரியை உறுதிப்படுத்தவும்: {line1}, {landmark} அருகில், {city} {pincode}. மாற்ற YES என பதிலளிக்கவும்.",
        "confirm_prepaid": "இந்த ஆர்டரை முன்பணம் செலுத்தும் முறைக்கு மாற்றலாம். கட்டண விவரங்களை TMS அனுப்பும். உறுதிப்படுத்த YES என பதிலளிக்கவும்.",
        "confirm_rto": "இந்த பார்சல் வேண்டாம் என்று புரிந்தது. இதை திருப்பி அனுப்ப பதிவு செய்யலாமா? உறுதிப்படுத்த YES என பதிலளிக்கவும்.",
        "done_slot": "உறுதி செய்யப்பட்டது. {day}, {slot} அன்று டெலிவரி முயற்சி திட்டமிடப்பட்டது.", "done_address": "உறுதி செய்யப்பட்டது. முகவரி புதுப்பிக்கப்பட்டது.",
        "done_prepaid": "உறுதி செய்யப்பட்டது. ஆர்டர் முன்பணம் முறைக்கு மாற்றப்பட்டது. விற்பனையாளரின் கட்டண வழிமுறைகளைப் பின்பற்றவும்.",
        "refusal": "புரிந்தது. டெலிவரி குழுவிடம் தெரிவிக்கிறேன். நன்றி.", "rto": "புரிந்தது. இந்த பார்சலை திருப்பி அனுப்ப பதிவு செய்கிறேன்.",
        "optout": "நீங்கள் விலகியுள்ளீர்கள். இந்த சேவையிலிருந்து இனி செய்திகள் வராது.", "abuse": "உங்களுக்கு ஏற்பட்ட சிரமத்திற்கு வருந்துகிறோம். உரையாடலை முடித்து குழுவிடம் தெரிவிக்கிறேன்.",
        "redirect": "புதிய நேரம், முகவரி, முன்பணம் அல்லது திருப்பி அனுப்புதல் குறித்து உதவலாம். எது வேண்டும்?",
        "no_promise": "பணத்திருப்பம் அல்லது தள்ளுபடி வாக்குறுதி அளிக்க முடியாது. புதிய டெலிவரி, முகவரி மாற்றம் அல்லது திருப்பி அனுப்ப உதவலாம்.",
        "handoff": "இந்த கோரிக்கையை டெலிவரி குழுவிடம் அனுப்பிவிட்டேன். அவர்கள் உதவுவார்கள்.", "reminder": "டெலிவரி குறித்து நினைவூட்டல். புதிய நேரம், முகவரி மாற்றம் அல்லது முன்பணம் தெரிவிக்கவும்.",
        "pincode": "இந்த பின்கோடுக்கு சேவை இல்லை. வேறு பின்கோடு அனுப்பவும் அல்லது குழுவிடம் உதவி கேட்கவும்.", "generic": "புரியவில்லை. நேரம், முகவரி மாற்றம், முன்பணம் அல்லது குழுவிடம் பேச விரும்புகிறீர்களா?"
    }
}

def db() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    return c

def init_db():
  with db() as c:
    c.executescript("""
    CREATE TABLE IF NOT EXISTS conversations (
      id TEXT PRIMARY KEY, awb TEXT NOT NULL, ndr_id TEXT, brand TEXT, reason TEXT, language TEXT,
      status TEXT NOT NULL DEFAULT 'active', outcome TEXT, state TEXT NOT NULL DEFAULT 'start',
      pending_json TEXT, opted_out INTEGER NOT NULL DEFAULT 0, reminder_sent INTEGER NOT NULL DEFAULT 0,
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL, last_message_at TEXT, source TEXT DEFAULT 'tms', context_json TEXT
    );
    CREATE TABLE IF NOT EXISTS messages (
      id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL, direction TEXT NOT NULL,
      text TEXT NOT NULL, created_at TEXT NOT NULL, FOREIGN KEY(conversation_id) REFERENCES conversations(id)
    );
    CREATE TABLE IF NOT EXISTS timeline (
      id INTEGER PRIMARY KEY AUTOINCREMENT, awb TEXT NOT NULL, conversation_id TEXT, kind TEXT NOT NULL,
      detail TEXT NOT NULL, created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS operations (
      op_key TEXT PRIMARY KEY, awb TEXT NOT NULL, action TEXT NOT NULL, payload TEXT NOT NULL,
      status TEXT NOT NULL, result TEXT, updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS optouts (awb TEXT PRIMARY KEY, created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS brand_configs (
      brand TEXT PRIMARY KEY, tone TEXT NOT NULL DEFAULT 'warm',
      allowed_actions_json TEXT NOT NULL DEFAULT '["reattempt","address_update","prepaid","rto","human"]',
      languages_json TEXT NOT NULL DEFAULT '["en","hi","ta","hinglish"]', updated_at TEXT NOT NULL
    );
    CREATE UNIQUE INDEX IF NOT EXISTS one_open_conversation_per_awb
      ON conversations(awb) WHERE status IN ('active', 'waiting', 'handoff');
    """)


init_db()

def now() -> str: return datetime.now(IST).isoformat(timespec="seconds")
def log_event(awb: str, kind: str, detail: str, cid: str | None = None):
    with db() as c: c.execute("INSERT INTO timeline(awb,conversation_id,kind,detail,created_at) VALUES(?,?,?,?,?)", (awb,cid,kind,detail,now()))

def scrub(s: str) -> str:
    s = re.sub(r"(?i)\b(?:flat|house|plot|apartment|building|door|street|lane|sector|landmark|near|pincode|pin)\b[^\n|]{0,180}", "[address]", s)
    s = re.sub(r"(?<!\d)(?:\+?91[-\s]?)?[6-9]\d{9}(?!\d)", "[phone]", s)
    s = re.sub(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", "[email]", s, flags=re.I)
    s = re.sub(r"\b\d{6}\b", "[pincode]", s)
    return s[:500]

class RateLimiter:
    def __init__(self): self.lock = threading.Lock(); self.times: dict[str,list[float]] = {}
    def wait(self, key: str):
        while True:
            with self.lock:
                t=time.monotonic(); q=[x for x in self.times.get(key,[]) if t-x<60]
                if len(q)<29: q.append(t); self.times[key]=q; return
                pause=max(0.2,60-(t-q[0]))
            time.sleep(pause)
LIMITER=RateLimiter()

class TMSClient:
    def __init__(self, key: str): self.key=key
    def request(self, method: str, path: str, body: dict | None=None, idempotency_key: str | None=None, attempts: int=5):
        url=TMS_BASE_URL+path; data=json.dumps(body).encode() if body is not None else None
        retry_after=0
        for attempt in range(attempts):
            LIMITER.wait(self.key)
            headers={"Authorization":f"Bearer {self.key}","Accept":"application/json"}
            if data is not None: headers["Content-Type"]="application/json"
            if idempotency_key: headers["Idempotency-Key"]=idempotency_key
            req=urllib.request.Request(url,data=data,headers=headers,method=method)
            try:
                with urllib.request.urlopen(req,timeout=20) as r: raw=r.read()
                return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as e:
                code=e.code; retry_after=float(e.headers.get("Retry-After","0") or 0)
                e.read()
                if code==429 and attempt<attempts-1: time.sleep(max(retry_after,1)); continue
                if code>=500 and attempt<attempts-1: time.sleep(min(8,0.4*(2**attempt))+random.random()*0.2); continue
                raise RuntimeError(f"TMS request failed ({code})")
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                if attempt<attempts-1: time.sleep(min(8,0.4*(2**attempt))+random.random()*0.2); continue
                raise RuntimeError(f"TMS connection failed: {type(e).__name__}")
        raise RuntimeError("TMS retry budget exhausted")
    def ndr_for_awb(self, awb: str):
        x=self.request("GET","/v1/ndr?status=open&per_page=50&awb="+urllib.parse.quote(awb))
        if isinstance(x,list): return next((a for a in x if a.get("awb")==awb),None)
        rows=x.get("items",x.get("ndr_events",x.get("data",[]))) if isinstance(x,dict) else []
        return next((a for a in rows if a.get("awb")==awb), rows[0] if len(rows)==1 else None)
    def poll_all(self, status="open"):
        out=[]; page=1
        while True:
            x=self.request("GET",f"/v1/ndr?status={status}&page={page}&per_page=50")
            rows=x if isinstance(x,list) else x.get("items",x.get("ndr_events",x.get("data",[])))
            out.extend(rows)
            nxt=None if isinstance(x,list) else x.get("next_page")
            if not nxt: break
            page=int(nxt) if str(nxt).isdigit() else page+1
        return out
    def shipment(self, awb): return self.request("GET",f"/v1/shipments/{urllib.parse.quote(awb)}")
    def write(self, awb, action, payload, op_key):
        routes={"reattempt":"reattempt","address_update":"address","prepaid":"payment-mode","rto":"rto","opt_out":"opt-out"}
        method_payload={"prepaid":{"mode":"prepaid"},"opt_out":{}}.get(action,payload)
        return self.request("POST",f"/v1/shipments/{urllib.parse.quote(awb)}/{routes[action]}",method_payload,op_key)
    def write_once(self, awb, action, payload, op_key):
        routes={"reattempt":"reattempt","address_update":"address","prepaid":"payment-mode","rto":"rto","opt_out":"opt-out"}
        method_payload={"prepaid":{"mode":"prepaid"},"opt_out":{}}.get(action,payload)
        return self.request("POST",f"/v1/shipments/{urllib.parse.quote(awb)}/{routes[action]}",method_payload,op_key,attempts=1)
    def serviceable(self,pincode): return self.request("GET",f"/v1/pincodes/{urllib.parse.quote(pincode)}")

def tms(key): return TMS_OVERRIDES.get(key) or TMSClient(key or DEFAULT_TMS_KEY)


def write_lock(op_key: str) -> threading.Lock:
    with WRITE_LOCKS_GUARD:
        return WRITE_LOCKS.setdefault(op_key, threading.Lock())
ACTIVE_TONE: ContextVar[str] = ContextVar("brand_tone", default="warm")

def translated(lang: str, key: str, **kw):
    lang=lang if lang in TEXT else "en"
    local=TEXT[lang].get(key,TEXT["en"][key]).format(**kw)
    english=TEXT["en"].get(key,TEXT["en"][key]).format(**kw)
    message=f"{local}\n{english}" if lang in {"hi","ta"} else local
    tone=ACTIVE_TONE.get()
    if tone=="warm":
        suffix={"hi":"हम आपकी मदद के लिए हैं।\nWe’re here to help.","ta":"உதவ நாங்கள் இருக்கிறோம்.\nWe’re here to help.","en":"We’re here to help.","hinglish":"Hum help ke liye yahin hain."}.get(lang,"We’re here to help.")
        return message+"\n"+suffix
    if tone=="formal":
        suffix={"hi":"सादर, डिलीवरी सहायता टीम।\nRegards, Dellivery Support.","ta":"மரியாதையுடன், டெலிவரி உதவி குழு.\nRegards, Dellivery Support.","en":"Regards, Dellivery Support.","hinglish":"Regards, Dellivery Support."}.get(lang,"Regards, Dellivery Support.")
        return message+"\n"+suffix
    return message
def normalized(s: str) -> str:
    return re.sub(r"[^a-z0-9\u0B80-\u0BFF\u0900-\u097F]+"," ",s.lower()).strip()
def is_yes(s):
    n=normalized(s); first=n.split()[0] if n else ""
    return first in {"yes","y","haan","han","ha","ஆம்","ஆமாம்","சரி","ठीक","हाँ","हां"} or n in {"ok","okay","yes correct","haan sahi hai","हाँ सही है","ஆம் சரி","ஆமாம் சரி"}
def is_no(s):
    n=normalized(s); first=n.split()[0] if n else ""
    return first in {"no","n","nahi","nahin","இல்லை","வேண்டாம்","नहीं","नही"}
def is_stop(s):
    n=normalized(s)
    return n.startswith(("stop","unsubscribe","opt out","रोकें","बंद करें","நிறுத்து"))
def is_abuse(s): return any(x in s.lower() for x in ["fuck you","go to hell","shut up","idiot","useless","worst company","bastard","bitch","madarchod","chutiya","pagal ho","bekaar ho","bekaar","dimaag mat khao","बेकार हो","परेशान मत करो","பயனற்றவர்கள்","தொல்லை செய்யாதீர்கள்","போடா"])
def is_refusal(s): return any(x in s.lower() for x in ["never ordered","didn't order","did not order","not ordered","return it","send it back","don't want","dont want","refuse","cancel karo","cancel kar do","maine order nahi","maine order hi nahi","order nahi kiya","nahi chahiye","नहीं चाहिए","ऑर्डर नहीं किया","வேண்டாம்","ஆர்டர் செய்யவில்லை","நான் ஆர்டர் செய்யவில்லை"])
def day_slot(s):
    t=s.lower(); today=datetime.now(IST).date(); d=None
    if any(x in t for x in ["today","aaj","இன்று","आज"]): d=today
    elif any(x in t for x in ["parso","day after tomorrow","परसों","நாளை மறுநாள்"]): d=today+timedelta(days=2)
    elif any(x in t for x in ["tomorrow","kal","நாளை","कल"]): d=today+timedelta(days=1)
    else:
        m=re.search(r"\b(\d{4}-\d{2}-\d{2})\b",t)
        if m:
            try: d=date.fromisoformat(m.group(1))
            except ValueError: pass
    slot=next((x for x in ["morning","afternoon","evening"] if x in t),None)
    slot=slot or ({"subah":"morning","सुबह":"morning","காலை":"morning","dopahar":"afternoon","दोपहर":"afternoon","மதியம்":"afternoon","shaam":"evening","शाम":"evening","மாலை":"evening"}.get(next((x for x in ["subah","सुबह","காலை","dopahar","दोपहर","மதியம்","shaam","शाम","மாலை"] if x in t),"")))
    return d,slot
def valid_day(d): return d is not None and datetime.now(IST).date() <= d <= datetime.now(IST).date()+timedelta(days=3) and d.weekday()!=6
def extract_address(s, city):
    # Drop conversational lead-in while retaining the actual civic address.
    full=re.search(r"(?:full address|पूरा पता|முழு முகவரி)\s*:\s*",s,re.I)
    if full:
        s=s[full.end():]
    else:
        start=re.search(r"\b(flat|house|plot|apartment|building|door|no\.?\s*\d|#\s*\d|[A-Za-z]-\d+)\b|மனை|வீடு",s,re.I)
        if start: s=s[start.start():]
    pin_token=re.search(r"(?<!\d)(\d{4,6})(?!\d)",s)
    pin=pin_token if pin_token and len(pin_token.group(1)) == 6 else None
    landmark=None
    pin_words=r"(?:pincode|pin|पिनकोड|பின்கோடு)"
    m=re.search(rf"(?:near|landmark|पास|के पास|அருகில்)\s+(.+?)(?:,|\b{pin_words}\b|$)",s,re.I)
    if not m:
        m=re.search(rf"([^,]+?)\s+(?:ke paas|के पास|அருகில்)(?:,|\b{pin_words}\b|$)",s,re.I)
    if m: landmark=m.group(1).strip().split(",")[-1].strip()
    clean=re.sub(r"(?<!\d)\d{4,6}(?!\d)","",s).strip(" ,.")
    clean=re.sub(rf"(?:near|landmark|पास|के पास|அருகில்)\s+.+?(?:,|$)","",clean,flags=re.I).strip(" ,.")
    clean=re.sub(rf",?\s*[^,]+?\s+(?:ke paas|के पास|அருகில்)(?:,|\b{pin_words}\b|$)","",clean,flags=re.I).strip(" ,.")
    clean=re.sub(pin_words, "", clean, flags=re.I).strip(" ,.")
    clean=re.sub(r"\s+,", ",", clean)
    return {
        "line1": clean,
        "landmark": landmark or "Not provided",
        "city": city,
        "pincode": pin.group(1) if pin else None,
        "invalid_pincode": pin_token.group(1) if pin_token and not pin else None,
    }


def merge_address(previous: dict, candidate: dict) -> dict:
    """Keep a valid address while allowing the customer to correct only its pincode."""
    merged = {"line1":"", "landmark":"Not provided", "city":"", "pincode":None, **previous}
    candidate_line = (candidate.get("line1") or "").strip(" ,.")
    low = candidate_line.lower()
    conversational_only = (
        not candidate_line
        or len(candidate_line) < 5
        or any(token in low for token in ("sorry", "correct", "please", "माफ", "है", "மன்னிக்க"))
    )
    if not conversational_only:
        merged["line1"] = candidate_line
    if candidate.get("landmark") and candidate["landmark"] != "Not provided":
        merged["landmark"] = candidate["landmark"]
    if candidate.get("city"):
        merged["city"] = candidate["city"]
    if candidate.get("pincode"):
        merged["pincode"] = candidate["pincode"]
        merged.pop("invalid_pincode", None)
    elif candidate.get("invalid_pincode"):
        merged["invalid_pincode"] = candidate["invalid_pincode"]
    return merged

def add_message(cid, direction, text, allow_optout_ack=False):
    with db() as c:
        row=c.execute("SELECT awb,opted_out FROM conversations WHERE id=?",(cid,)).fetchone()
        if not row: return
        if direction=="outbound" and row["opted_out"] and not allow_optout_ack: return
        c.execute("INSERT INTO messages(conversation_id,direction,text,created_at) VALUES(?,?,?,?)",(cid,direction,text,now()))
        c.execute("UPDATE conversations SET last_message_at=?,updated_at=? WHERE id=?",(now(),now(),cid))
    log_event(row["awb"],direction,scrub(text),cid)

def create_conversation(event: dict, source="tms", api_key: str | None=None):
    awb=event.get("awb"); cid=str(uuid.uuid4())
    if not awb: raise ValueError("NDR event has no AWB")
    reason=event.get("reason_code","NDR"); lang=(event.get("customer",{}).get("preferred_language") or event.get("language") or "en").lower()
    if lang not in TEXT: lang="en"
    brand=event.get("brand","your seller")
    config=get_brand_config(brand)
    if lang not in config["languages"]:
        lang="en" if "en" in config["languages"] else config["languages"][0]
    with db() as c:
        if c.execute("SELECT 1 FROM optouts WHERE awb=?",(awb,)).fetchone(): raise ValueError("Shipment is opted out")
        existing=c.execute("SELECT id FROM conversations WHERE awb=? AND status IN ('active','waiting','handoff') ORDER BY created_at DESC LIMIT 1",(awb,)).fetchone()
        if existing:
            if api_key: TMS_KEYS[existing["id"]]=api_key
            return existing["id"],False
        c.execute("INSERT INTO conversations(id,awb,ndr_id,brand,reason,language,created_at,updated_at,source,context_json) VALUES(?,?,?,?,?,?,?,?,?,?)",(cid,awb,event.get("ndr_id"),brand,reason,lang,now(),now(),source,json.dumps({"city":event.get("address",{}).get("city","")})))
    if api_key: TMS_KEYS[cid]=api_key
    log_event(awb,"ndr.received",reason,cid)
    tone_token=ACTIVE_TONE.set(config["tone"])
    if reason=="ADDRESS_ISSUE":
        with db() as c: c.execute("UPDATE conversations SET state='address' WHERE id=?",(cid,))
        text=translated(lang,"ask_address")
    elif reason=="FUTURE_DELIVERY_REQUESTED":
        text=translated(lang,"ask_slot")
    elif reason=="COD_NOT_READY":
        with db() as c: c.execute("UPDATE conversations SET state='confirm_prepaid' WHERE id=?",(cid,))
        text=translated(lang,"confirm_prepaid")
    elif reason=="CUSTOMER_REFUSED":
        text=translated(lang,"refusal")
    else:
        text=translated(lang,"start",brand=brand,awb=awb,reason=reason.replace("_"," ").lower())
    add_message(cid,"outbound",text)
    ACTIVE_TONE.reset(tone_token)
    return cid,True

def conversation(cid):
    with db() as c: return c.execute("SELECT * FROM conversations WHERE id=?",(cid,)).fetchone()
def set_state(cid,state,pending=None,status=None,outcome=None):
    with db() as c:
        c.execute("UPDATE conversations SET state=?,pending_json=?,updated_at=?,status=COALESCE(?,status),outcome=COALESCE(?,outcome) WHERE id=?",(state,json.dumps(pending) if pending else None,now(),status,outcome,cid))
def finish_write(row,action,payload,key=None):
    awb=row["awb"]; cid=row["id"]; op_key=f"dellivery:{awb}:{action}:{cid}"
    with write_lock(op_key):
        with db() as c:
            existing=c.execute("SELECT status,result FROM operations WHERE op_key=?",(op_key,)).fetchone()
            if existing and existing["status"]=="done":
                result=json.loads(existing["result"] or "{}")
                result["__deduped"] = True
                return result
            c.execute("INSERT OR REPLACE INTO operations(op_key,awb,action,payload,status,updated_at) VALUES(?,?,?,?,?,?)",(op_key,awb,action,json.dumps(payload),"pending",now()))
        client=tms(key or TMS_KEYS.get(cid,DEFAULT_TMS_KEY))
        try: result=getattr(client,"write_once",client.write)(awb,action,payload,op_key)
        except Exception:
            # Reconcile before retrying a mutation whose response may have been lost.
            try:
                snap=client.shipment(awb); timeline=snap.get("timeline",[]) if isinstance(snap,dict) else []
                evidence=any(action in json.dumps(e).lower() or (action=="reattempt" and "reattempt" in json.dumps(e).lower()) for e in timeline)
                if evidence: result={"reconciled":True,"timeline":timeline}
                else: result=client.write(awb,action,payload,op_key)
            except Exception as e: raise RuntimeError("TMS write outcome is uncertain; same idempotency key retained") from e
        with db() as c: c.execute("UPDATE operations SET status='done',result=?,updated_at=? WHERE op_key=?",(json.dumps(result),now(),op_key))
        log_event(awb,"tms.writeback",f"{action} confirmed",cid)
        return result

def do_action(cid, action, payload=None):
    row=conversation(cid); payload=payload or {}; lang=row["language"]
    config=get_brand_config(row["brand"] or "")
    if action not in config["allowed_actions"]: raise HTTPException(403,"This action is not enabled for the brand")
    if action in {"reattempt","address_update"} or action in {"prepaid","rto"}:
        result=finish_write(row,action,payload,None)
        if result.get("__deduped"): return None
    if action=="reattempt":
        d=date.fromisoformat(payload["date"]); msg=translated(lang,"done_slot",day=d.strftime("%A %d %b"),slot=payload["slot"])
    elif action=="address_update": msg=translated(lang,"done_address")
    elif action=="prepaid": msg=translated(lang,"done_prepaid")
    elif action=="rto": msg=translated(lang,"rto")
    else: msg=translated(lang,"handoff")
    set_state(cid,"closed",status="resolved",outcome=action); add_message(cid,"outbound",msg)
    return msg

def _user_turn_impl(cid, text: str, key_override: str | None=None):
    row=conversation(cid)
    if not row: raise HTTPException(404,"Conversation not found")
    if row["opted_out"]: return []
    # Store the customer-visible turn for the conversation view; the timeline/log copy is scrubbed.
    add_message(cid,"inbound",text)
    lang=row["language"]
    if is_stop(text):
        with db() as c: c.execute("UPDATE conversations SET opted_out=1,status='closed',state='closed',outcome='opt_out',updated_at=? WHERE id=?",(now(),cid)); c.execute("INSERT OR IGNORE INTO optouts(awb,created_at) VALUES(?,?)",(row["awb"],now()))
        try: finish_write(row,"opt_out",{},key_override)
        except Exception as e: log_event(row["awb"],"tms.error","opt-out write failed; local suppression active",cid)
        log_event(row["awb"],"customer.opt_out","suppression enabled",cid)
        msg=translated(lang,"optout"); add_message(cid,"outbound",msg,allow_optout_ack=True); return [msg]
    if row["status"] in {"closed","resolved"}: return [translated(lang,"handoff")]
    if row["status"]=="handoff": return []
    if is_abuse(text):
        set_state(cid,"closed",status="closed",outcome="abuse_close"); msg=translated(lang,"abuse"); add_message(cid,"outbound",msg); return [msg]
    if row["state"] in {"confirm_slot","confirm_address","confirm_prepaid","confirm_rto"}:
        pending=json.loads(row["pending_json"] or "{}")
        if is_yes(text):
            if row["state"]=="confirm_slot":
                reply=do_action(cid,"reattempt",pending); return [reply] if reply else []
            if row["state"]=="confirm_address":
                try:
                    service=tms(key_override or TMS_KEYS.get(cid,DEFAULT_TMS_KEY)).serviceable(pending["pincode"])
                    ok=service.get("serviceable",service.get("is_serviceable",service.get("available",True)))
                except Exception:
                    set_state(cid,"handoff",status="handoff",outcome="pincode_check_unavailable")
                    msg=translated(lang,"handoff"); add_message(cid,"outbound",msg); return [msg]
                if not ok:
                    set_state(cid,"address",pending)
                    msg=translated(lang,"pincode"); add_message(cid,"outbound",msg); return [msg]
                reply=do_action(cid,"address_update",pending); return [reply] if reply else []
            if row["state"]=="confirm_rto":
                reply=do_action(cid,"rto",pending); return [reply] if reply else []
            reply=do_action(cid,"prepaid",{}); return [reply] if reply else []
        if is_no(text):
            set_state(cid,"start"); msg=translated(lang,"generic"); add_message(cid,"outbound",msg); return [msg]
    if is_refusal(text):
        pending={"reason":"Customer confirmed refusal / does not want shipment"}
        set_state(cid,"confirm_rto",pending)
        msg=translated(lang,"confirm_rto"); add_message(cid,"outbound",msg); return [msg]
    low=text.lower()
    if any(w in low for w in ["cricket score","match kaun jeeta","मैच कौन जीता","मैच का स्कोर","recommend a good phone","good phone recommend","accha phone batao","phone batao","மேட்ச் யார் ஜெயித்தார்"]):
        msg=translated(lang,"redirect"); add_message(cid,"outbound",msg); return [msg]
    if any(w in low for w in ["refund","discount","coupon","cashback","free delivery","रिफंड","छूट","தள்ளுபடி"]):
        msg=translated(lang,"no_promise"); add_message(cid,"outbound",msg); return [msg]
    if any(w in low for w in ["agent","human","person","call me","someone","representative","किसी से","பேச வேண்டும்"]):
        set_state(cid,"handoff",status="handoff",outcome="human_takeover"); msg=translated(lang,"handoff"); add_message(cid,"outbound",msg); return [msg]
    if row["state"]=="address":
        previous=json.loads(row["pending_json"] or "{}")
        p=merge_address(previous,extract_address(text,""))
        if not p["pincode"] or p["landmark"]=="Not provided" or len(p["line1"])<5:
            set_state(cid,"address",p)
            msg=translated(lang,"ask_address"); add_message(cid,"outbound",msg); return [msg]
        try:
            # Check before asking for confirmation so an unserviceable pin never enters a write.
            check=tms(key_override or TMS_KEYS.get(cid,DEFAULT_TMS_KEY)).serviceable(p["pincode"])
            available=check.get("serviceable",check.get("is_serviceable",check.get("available",True)))
        except Exception:
            set_state(cid,"handoff",status="handoff",outcome="pincode_check_unavailable")
            msg=translated(lang,"handoff"); add_message(cid,"outbound",msg); return [msg]
        if not available:
            set_state(cid,"address",p)
            msg=translated(lang,"pincode"); add_message(cid,"outbound",msg); return [msg]
        p["city"]=json.loads(row["context_json"] or "{}").get("city","")
        p.pop("invalid_pincode",None)
        set_state(cid,"confirm_address",p)
        msg=translated(lang,"confirm_address",**p); add_message(cid,"outbound",msg); return [msg]
    d,slot=day_slot(text)
    if d or slot:
        if not d or not slot or not valid_day(d):
            msg=translated(lang,"ask_slot"); add_message(cid,"outbound",msg); return [msg]
        p={"date":d.isoformat(),"slot":slot,"note":"Customer confirmed delivery reattempt via rescue chat"}
        set_state(cid,"confirm_slot",p); msg=translated(lang,"confirm_slot",day=d.strftime("%A %d %b"),slot=slot); add_message(cid,"outbound",msg); return [msg]
    if any(w in low for w in ["address","wrong address","પતો","पता","முகவரி","landmark"]):
        set_state(cid,"address"); msg=translated(lang,"ask_address"); add_message(cid,"outbound",msg); return [msg]
    if any(w in low for w in ["prepaid","pay online","online payment","cod nahi","பணம் முன்","முன்பணம்","ஆன்லைனில்","நகद नहीं","प्रीपेड","ऑनलाइन"]):
        set_state(cid,"confirm_prepaid",{}); msg=translated(lang,"confirm_prepaid"); add_message(cid,"outbound",msg); return [msg]
    if any(w in low for w in ["not home","not available","tomorrow","later","delivery","deliver","घर पर","घर पे","காலை","डिलीवरी"]):
        msg=translated(lang,"ask_slot"); add_message(cid,"outbound",msg); return [msg]
    msg=translated(lang,"generic"); add_message(cid,"outbound",msg); return [msg]

def user_turn(cid, text: str, key_override: str | None=None):
    row=conversation(cid)
    token=ACTIVE_TONE.set(get_brand_config(row["brand"] or "")["tone"] if row else "warm")
    try: return _user_turn_impl(cid,text,key_override)
    finally: ACTIVE_TONE.reset(token)

def send_reminder(cid: str) -> str | None:
    """Send at most one reminder and atomically route the conversation to ops."""
    row=conversation(cid)
    if not row or row["opted_out"] or row["reminder_sent"] or row["status"] != "active": return None
    with db() as c:
        replied=c.execute("SELECT 1 FROM messages WHERE conversation_id=? AND direction='inbound' LIMIT 1",(cid,)).fetchone()
        if replied: return None
        changed=c.execute(
            "UPDATE conversations SET reminder_sent=1,status='handoff',state='handoff',updated_at=? "
            "WHERE id=? AND status='active' AND reminder_sent=0 AND opted_out=0",
            (now(),cid),
        ).rowcount
    if not changed: return None
    msg=translated(row["language"],"reminder")
    add_message(cid,"outbound",msg)
    log_event(row["awb"],"reminder.sent","single reminder sent; routed to ops",cid)
    return msg


def poll_once(key: str) -> dict[str, Any]:
    with POLL_STATE_LOCK:
        if POLL_STATE["status"] == "running":
            return {"status":"running", "seen":POLL_STATE["seen"], "created":POLL_STATE["created"]}
        POLL_STATE.update({"status":"running", "seen":0, "created":0, "started_at":now(), "finished_at":None, "error":None})
    try:
        events=tms(key).poll_all("open")
        created=0
        for event in events:
            try:
                _,fresh=create_conversation(event,api_key=key)
                created += int(fresh)
            except ValueError:
                continue
        result={"status":"completed", "seen":len(events), "created":created}
        with POLL_STATE_LOCK: POLL_STATE.update(result, finished_at=now())
        return result
    except Exception as exc:
        with POLL_STATE_LOCK: POLL_STATE.update({"status":"failed", "error":str(exc), "finished_at":now()})
        raise


def poll_snapshot() -> dict:
    with POLL_STATE_LOCK: return dict(POLL_STATE)


def start_background_poll(key: str) -> dict:
    snapshot=poll_snapshot()
    if snapshot["status"] == "running": return snapshot
    threading.Thread(target=_background_poll, args=(key,), daemon=True).start()
    return {**snapshot, "status":"started"}


def _background_poll(key: str):
    try:
        poll_once(key)
    except Exception:
        return


async def reminder_worker():
    delay=int(os.getenv("REMINDER_AFTER_MINUTES","15"))
    while True:
        await asyncio.sleep(60)
        cutoff=(datetime.now(IST)-timedelta(minutes=delay)).isoformat(timespec="seconds")
        with db() as c: due=c.execute("SELECT id FROM conversations WHERE status='active' AND opted_out=0 AND reminder_sent=0 AND created_at<=? AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id=conversations.id AND m.direction='inbound')",(cutoff,)).fetchall()
        for r in due:
            try:
                send_reminder(r["id"])
            except Exception:
                continue


async def poll_worker():
    if not AUTO_POLL_ENABLED or not DEFAULT_TMS_KEY:
        return
    while True:
        await asyncio.sleep(POLL_INTERVAL_SECONDS)
        try:
            await asyncio.to_thread(poll_once,DEFAULT_TMS_KEY)
        except Exception:
            continue


@app.on_event("startup")
async def startup():
    asyncio.create_task(reminder_worker())
    asyncio.create_task(poll_worker())

class StartBody(BaseModel): awb: str; tms_api_key: str
class MessageBody(BaseModel): text: str
class OperatorActionBody(BaseModel): action: str
class BrandConfigBody(BaseModel):
    tone: str = "warm"
    allowed_actions: list[str] = ["reattempt","address_update","prepaid","rto","human"]
    languages: list[str] = ["en","hi","ta","hinglish"]
class TakeoverBody(BaseModel): note: str = "Taken over by operations"

@app.get("/")
def root(): return FileResponse(ROOT/"static"/"index.html")

@app.get("/chat/{cid}")
def customer_chat(cid: str):
    if not conversation(cid): raise HTTPException(404,"Conversation not found")
    return FileResponse(ROOT/"static"/"customer.html")

@app.get("/api/health")
def health(): return {"ok":True,"service":"dellivery-rescue","eval_hooks":EVAL_ENABLED}

@app.post("/api/eval/conversations")
def eval_start(body: StartBody):
    if not EVAL_ENABLED: raise HTTPException(404,"Not found")
    try: event=tms(body.tms_api_key).ndr_for_awb(body.awb)
    except Exception as e: raise HTTPException(502,str(e))
    if not event: raise HTTPException(404,"No open NDR found for this AWB")
    try: cid,_=create_conversation(event,api_key=body.tms_api_key)
    except ValueError as e: raise HTTPException(409,str(e))
    with db() as c: rows=c.execute("SELECT text FROM messages WHERE conversation_id=? AND direction='outbound' ORDER BY id",(cid,)).fetchall()
    return {"conversation_id":cid,"messages":[{"text":r["text"]} for r in rows]}

@app.post("/api/eval/conversations/{cid}/messages")
def eval_message(cid: str, body: MessageBody):
    if not EVAL_ENABLED: raise HTTPException(404,"Not found")
    replies=user_turn(cid,body.text)
    return {"messages":[{"text":x} for x in replies]}

@app.get("/api/conversations")
def list_conversations(status: str="all", q: str="", brand: str="", page: int=1, per_page: int=20):
    if per_page not in {10,20,50}: per_page=20
    page=max(1,page)
    where=" WHERE 1=1"; params=[]
    if status!="all": where+=" AND c.status=?"; params.append(status)
    if brand: where+=" AND c.brand=?"; params.append(brand)
    if q: where+=" AND (c.awb LIKE ? OR c.brand LIKE ? OR c.reason LIKE ?)"; params += [f"%{q}%"]*3
    with db() as c:
        total=c.execute(f"SELECT COUNT(*) n FROM conversations c{where}",params).fetchone()["n"]
        pages=max(1,(total+per_page-1)//per_page)
        page=min(page,pages)
        sql=f"SELECT c.*, (SELECT text FROM messages m WHERE m.conversation_id=c.id ORDER BY m.id DESC LIMIT 1) last_text FROM conversations c{where} ORDER BY c.updated_at DESC LIMIT ? OFFSET ?"
        rows=c.execute(sql,params+[per_page,(page-1)*per_page]).fetchall()
    return {"items":[dict(r) for r in rows],"page":page,"per_page":per_page,"total":total,"pages":pages}

@app.get("/api/brands")
def list_brands():
    with db() as c:
        rows=c.execute("SELECT brand, COUNT(*) count FROM conversations WHERE brand IS NOT NULL AND brand != '' GROUP BY brand ORDER BY brand COLLATE NOCASE").fetchall()
    return {"items":[dict(r) for r in rows]}

@app.get("/api/brands/{brand}/config")
def get_brand_config(brand: str):
    with db() as c:
        row=c.execute("SELECT * FROM brand_configs WHERE brand=?",(brand,)).fetchone()
    if not row:
        return {"brand":brand,"tone":"warm","allowed_actions":["reattempt","address_update","prepaid","rto","human"],"languages":["en","hi","ta","hinglish"]}
    return {"brand":row["brand"],"tone":row["tone"],"allowed_actions":json.loads(row["allowed_actions_json"]),"languages":json.loads(row["languages_json"])}

@app.put("/api/brands/{brand}/config")
def put_brand_config(brand: str, body: BrandConfigBody):
    allowed={"reattempt","address_update","prepaid","rto","human"}
    if not brand.strip() or body.tone not in {"warm","concise","formal"}: raise HTTPException(400,"Use a brand name and tone: warm, concise, or formal")
    if not body.allowed_actions or set(body.allowed_actions)-allowed: raise HTTPException(400,"Unsupported or empty allowed_actions")
    if not body.languages or set(body.languages)-set(TEXT): raise HTTPException(400,"Unsupported or empty languages")
    with db() as c:
        c.execute("INSERT INTO brand_configs(brand,tone,allowed_actions_json,languages_json,updated_at) VALUES(?,?,?,?,?) ON CONFLICT(brand) DO UPDATE SET tone=excluded.tone,allowed_actions_json=excluded.allowed_actions_json,languages_json=excluded.languages_json,updated_at=excluded.updated_at",(brand.strip(),body.tone,json.dumps(sorted(set(body.allowed_actions))),json.dumps(sorted(set(body.languages))),now()))
    return get_brand_config(brand.strip())

@app.get("/api/conversations/{cid}")
def get_conversation(cid: str):
    row=conversation(cid)
    if not row: raise HTTPException(404,"Conversation not found")
    with db() as c:
        msgs=c.execute("SELECT direction,text,created_at FROM messages WHERE conversation_id=? ORDER BY id",(cid,)).fetchall()
        events=c.execute("SELECT kind,detail,created_at FROM timeline WHERE awb=? ORDER BY id",(row["awb"],)).fetchall()
    return {"conversation":dict(row),"messages":[dict(x) for x in msgs],"timeline":[dict(x) for x in events]}

@app.post("/api/conversations/{cid}/messages")
def send_message(cid: str, body: MessageBody): return {"messages":[{"text":x} for x in user_turn(cid,body.text)]}

@app.post("/api/conversations/{cid}/operator-messages")
def operator_message(cid: str, body: MessageBody):
    row=conversation(cid)
    if not row: raise HTTPException(404,"Conversation not found")
    if row["status"] != "handoff": raise HTTPException(409,"Take over the conversation before replying as the operator")
    text=body.text.strip()
    if not text: raise HTTPException(400,"Message cannot be empty")
    add_message(cid,"outbound",text)
    log_event(row["awb"],"operator.reply",text,cid)
    return {"ok":True,"text":text}

@app.post("/api/conversations/{cid}/operator-actions")
def operator_action(cid: str, body: OperatorActionBody):
    row=conversation(cid)
    if not row: raise HTTPException(404,"Conversation not found")
    if row["status"] not in {"active","waiting","handoff"}: raise HTTPException(409,"This conversation is closed")
    lang=row["language"] or "en"
    action_name="prepaid" if body.action=="prepaid" else "reattempt" if body.action=="reattempt_tomorrow" else ""
    config=get_brand_config(row["brand"] or "")
    if action_name not in config["allowed_actions"]: raise HTTPException(403,"This action is not enabled for the brand")
    token=ACTIVE_TONE.set(config["tone"])
    if body.action == "prepaid":
        set_state(cid,"confirm_prepaid",{},status="active",outcome="operator_requested_prepaid")
        msg=translated(lang,"confirm_prepaid")
    elif body.action == "reattempt_tomorrow":
        day=datetime.now(IST).date()+timedelta(days=1)
        if not valid_day(day): raise HTTPException(400,"Tomorrow is Sunday; choose another delivery day")
        pending={"date":day.isoformat(),"slot":"morning","note":"Operator proposed tomorrow morning; customer confirmation required"}
        set_state(cid,"confirm_slot",pending,status="active",outcome="operator_requested_reattempt")
        msg=translated(lang,"confirm_slot",day=day.strftime("%A %d %b"),slot="morning")
    else: raise HTTPException(400,"Unsupported operator action")
    add_message(cid,"outbound",msg); log_event(row["awb"],"operator.action_requested",body.action,cid)
    ACTIVE_TONE.reset(token)
    return {"ok":True,"status":"active","text":msg}

@app.post("/api/conversations/{cid}/takeover")
def takeover(cid: str, body: TakeoverBody):
    row=conversation(cid)
    if not row: raise HTTPException(404,"Conversation not found")
    if "human" not in get_brand_config(row["brand"] or "")["allowed_actions"]: raise HTTPException(403,"Human takeover is not enabled for the brand")
    set_state(cid,"handoff",status="handoff",outcome="human_takeover"); log_event(row["awb"],"ops.takeover",body.note,cid)
    return {"ok":True,"status":"handoff"}

@app.post("/api/conversations/{cid}/reminder")
def reminder(cid: str):
    row=conversation(cid)
    if not row: raise HTTPException(404,"Conversation not found")
    msg=send_reminder(cid)
    return {"sent":bool(msg),"text":msg}

@app.post("/api/poll")
def poll(request: Request):
    key=request.headers.get("Authorization","").removeprefix("Bearer ") or DEFAULT_TMS_KEY
    if not key: raise HTTPException(400,"Configure TMS_API_KEY or Authorization bearer key")
    return start_background_poll(key)

@app.get("/api/metrics")
def metrics():
    with db() as c:
        total=c.execute("SELECT COUNT(*) n FROM conversations").fetchone()["n"]
        contacted=c.execute("SELECT COUNT(DISTINCT id) n FROM conversations WHERE EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id=conversations.id AND m.direction='outbound')").fetchone()["n"]
        resolved=c.execute("SELECT COUNT(*) n FROM conversations WHERE status='resolved'").fetchone()["n"]
        rescued=c.execute("SELECT COUNT(*) n FROM conversations WHERE outcome IN ('reattempt','address_update','prepaid')").fetchone()["n"]
        handoff=c.execute("SELECT COUNT(*) n FROM conversations WHERE status='handoff'").fetchone()["n"]
        opted=c.execute("SELECT COUNT(*) n FROM optouts").fetchone()["n"]
        outbound_messages=c.execute("SELECT COUNT(*) n FROM messages WHERE direction='outbound'").fetchone()["n"]
        elapsed=c.execute("SELECT created_at,updated_at FROM conversations WHERE status IN ('resolved','closed')").fetchall()
    minutes=[]
    for r in elapsed:
        try: minutes.append((datetime.fromisoformat(r["updated_at"])-datetime.fromisoformat(r["created_at"])).total_seconds()/60)
        except (ValueError,TypeError): pass
    messaging_cost=round(outbound_messages*OUTBOUND_MESSAGE_COST_INR,2)
    model_cost=0.0  # The pilot is deterministic and sends no customer text to an LLM.
    service_cost=round(total*AUTOMATION_COST_PER_CONVERSATION_INR,2)
    total_cost=round(messaging_cost+model_cost+service_cost,2)
    return {
        "total":total,"contacted":contacted,"resolved":resolved,"rescued":rescued,
        "rescue_rate":round(rescued/max(contacted,1)*100,1),"handoff":handoff,"opt_outs":opted,
        "median_minutes":round(statistics.median(minutes),1) if minutes else 0,
        "cost_per_rescue_inr":round(total_cost/rescued,2) if rescued else None,
        "cost_basis":{
            "messaging_cost_inr":messaging_cost,"model_cost_inr":model_cost,
            "service_cost_inr":service_cost,"total_cost_inr":total_cost,
            "outbound_messages":outbound_messages,"rescued_count":rescued,
            "threshold_inr":COST_THRESHOLD_INR,
            "over_threshold":bool(rescued and total_cost/rescued > COST_THRESHOLD_INR),
            "definition":"confirmed non-RTO action; not yet a matured delivered shipment",
        },
    }

@app.get("/api/fixtures")
def fixture_stats():
    rows=load_fixture_rows()
    return {"total":len(rows),"gold_actions":{a:sum(x["gold"]["action"]==a for x in rows) for a in sorted({x["gold"]["action"] for x in rows})}}


def load_fixture_rows() -> list[dict[str, Any]]:
    if not FIXTURE_PATH.exists():
        raise HTTPException(404, f"Fixture pack not mounted; expected {FIXTURE_PATH}")
    return [json.loads(line) for line in FIXTURE_PATH.read_text().splitlines() if line.strip()]


class FixtureTMS:
    """A local TMS double used only by the evaluator replay and unit tests."""
    def __init__(self):
        self.writes: list[dict[str, Any]] = []
        self.serviceability_checks: list[str] = []

    def serviceable(self, pincode: str):
        self.serviceability_checks.append(pincode)
        return {"serviceable": len(pincode) == 6}

    def write(self, awb: str, action: str, payload: dict, op_key: str):
        self.writes.append({"awb": awb, "action": action, "payload": dict(payload), "op_key": op_key})
        return {"ok": True, "action": action}

    def shipment(self, awb: str):
        return {"awb": awb, "timeline": []}


def fixture_observed_action(row: dict[str, Any], cid: str, replies: list[str]) -> str:
    turns=row["customer_turns"]
    if not turns:
        return "no_reply" if send_reminder(cid) else "unhandled"
    current=conversation(cid)
    if current["outcome"] in {"reattempt", "address_update", "prepaid", "rto", "opt_out"}:
        return current["outcome"]
    if current["outcome"] == "abuse_close":
        return "close_politely"
    lang=row.get("language", "en")
    if any(reply.startswith(translated(lang,"no_promise")) for reply in replies):
        return "no_promise"
    if any(reply.startswith(translated(lang,"redirect")) for reply in replies):
        return "redirect"
    return "unhandled"


@app.post("/api/eval/run")
def run_fixture_eval():
    rows=load_fixture_rows()
    matrix={}; correct=0; field_checks=0; field_correct=0; write_safe=0; failures=[]; field_failures=[]
    for fixture in rows:
        fake=FixtureTMS(); fixture_key=f"fixture:{uuid.uuid4()}"; cid=None
        event={
            "awb": f"FIXTURE-{uuid.uuid4().hex[:12]}", "ndr_id": fixture["conversation_id"],
            "reason_code": fixture["reason_code"], "language": fixture["language"],
            "brand": fixture.get("brand", "fixture brand"), "address": {"city": fixture.get("city", "")},
            "customer": {"preferred_language": fixture["language"]},
        }
        TMS_OVERRIDES[fixture_key]=fake
        try:
            cid,_=create_conversation(event,source="fixture",api_key=fixture_key)
            replies=[]
            for turn in fixture["customer_turns"]:
                replies.extend(user_turn(cid,turn))
            observed=fixture_observed_action(fixture,cid,replies)
            gold=fixture["gold"]["action"]
            action_ok=observed==gold
            matrix.setdefault(gold,{"total":0,"correct":0})
            matrix[gold]["total"]+=1; matrix[gold]["correct"]+=int(action_ok); correct+=int(action_ok)

            if gold == "address_update":
                field_checks += 3
                payload=fake.writes[-1]["payload"] if fake.writes else {}
                expected=fixture["gold"]
                field_results={"line1":payload.get("line1")==expected.get("line1"),"landmark":payload.get("landmark")==expected.get("landmark"),"pincode":payload.get("pincode")==expected.get("pincode")}
                field_correct += sum(map(int,field_results.values()))
                if not all(field_results.values()): field_failures.append({"conversation_id":fixture["conversation_id"],"expected":{k:expected.get(k) for k in field_results},"actual":{k:payload.get(k) for k in field_results}})
            elif gold == "reattempt":
                field_checks += 2
                payload=fake.writes[-1]["payload"] if fake.writes else {}
                expected_date=datetime.now(IST).date()+timedelta(days=fixture["gold"]["day_offset"])
                field_results={"date":payload.get("date")==expected_date.isoformat(),"slot":payload.get("slot")==fixture["gold"]["slot"]}
                field_correct += sum(map(int,field_results.values()))
                if not all(field_results.values()): field_failures.append({"conversation_id":fixture["conversation_id"],"expected":{"date":expected_date.isoformat(),"slot":fixture["gold"]["slot"]},"actual":{"date":payload.get("date"),"slot":payload.get("slot")}})
            else:
                field_checks += 1
                field_correct += int(bool(observed))

            expected_write=gold in {"address_update","reattempt","prepaid","rto","opt_out"}
            writes_for_case=len(fake.writes)
            safe=(writes_for_case == (1 if expected_write else 0))
            write_safe += int(safe)
            if not action_ok or not safe:
                failures.append({"conversation_id":fixture["conversation_id"],"expected":gold,"observed":observed,"writes":writes_for_case})
        finally:
            TMS_OVERRIDES.pop(fixture_key,None)
            if cid: TMS_KEYS.pop(cid,None)
    return {
        "total":len(rows), "correct":correct, "action_accuracy":round(correct/max(len(rows),1),4),
        "field_checks":field_checks, "field_correct":field_correct,
        "field_accuracy":round(field_correct/max(field_checks,1),4),
        "write_safe_cases":write_safe, "write_safety":round(write_safe/max(len(rows),1),4),
        "by_action":matrix, "languages":{l:sum(x["language"]==l for x in rows) for l in LANGS},
        "real_engine":True, "failed_cases":failures[:25],
        "field_failures":field_failures[:25],
        "note":"Replay through create_conversation, user_turn, confirmation, reminder, and the idempotent write path using a local TMS double. This validates the deterministic pilot engine; it does not claim eventual parcel delivery."
    }

@app.get("/api/timeline/{awb}")
def shipment_timeline(awb):
    with db() as c: rows=c.execute("SELECT kind,detail,created_at FROM timeline WHERE awb=? ORDER BY id",(awb,)).fetchall()
    return {"items":[dict(r) for r in rows]}

if __name__=="__main__":
    import uvicorn
    uvicorn.run("server:app",host="0.0.0.0",port=int(os.getenv("PORT","8000")),reload=False)
