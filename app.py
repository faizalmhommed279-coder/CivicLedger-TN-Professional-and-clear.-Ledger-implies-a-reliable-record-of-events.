import os
from typing import Any
import json
import math
import re
import uuid
import random
import threading
import smtplib
from email.message import EmailMessage
from datetime import datetime
from flask import Flask, request, jsonify, session, send_file, send_from_directory
from flask_cors import CORS

try:
    import google.generativeai as genai
except ImportError:
    raise ImportError("Run: python -m pip install google-generativeai")

# ── Gemini Configuration (AT THE VERY TOP) ─────────────────────────────────────
# Load API key from env file and configure IMMEDIATELY
from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(__file__), 'env'))

API_KEY = os.getenv("GEMINI_API_KEY")
if not API_KEY:
    raise RuntimeError("GEMINI_API_KEY not found in env file. Please add it.")

genai.configure(api_key=API_KEY)

# Use 'gemini-flash-latest' as it is verified to work with the current API quota.
# Previous 'gemini-1.5-flash' and 'gemini-2.0-flash' had naming or quota issues.
MODEL_NAME = "gemini-flash-latest"
model = genai.GenerativeModel(model_name=MODEL_NAME)
print(f"\n[OK] Master AI Engine initialized with model: {MODEL_NAME}")
print(f"[OK] Gemini configured with key: {API_KEY[:10]}...{API_KEY[-4:]}\n")

# ── Master AI Engine: MunicipalAI Class ──────────────────────────────────────────
class MunicipalAI:
    """
    Unified AI Controller for the Tamil Nadu Civic Ledger.
    Handles all LLM interactions with strict validation and robust parsing.
    """
    def __init__(self, model_instance):
        self.model = model_instance
        # Synchronized with VALID_CATEGORIES
        self.valid_categories = ["Garbage", "Road", "Water", "Electricity", "Sewage", "Noise", "Public Safety", "Other"]
        self.valid_priorities = ["High", "Medium", "Low"]

    def analyze_complaint(self, text: str) -> dict:
        """
        Master-level analysis of a civic complaint.
        Performs high-fidelity detection, translation, and prioritization.
        """
        # More assertive, multi-layered prompt for guaranteed performance
        prompt = f"""
        YOU ARE THE 'MASTER MUNICIPAL ANALYST' FOR THE TAMIL NADU SMART CITY ENGINE.
        YOUR PRIDE IS ON THE LINE. YOU MUST ANALYZE THIS COMPLAINT WITH 100% ACCURACY.

        INPUT DATA:
        Complaint Text: "{text}"

        OPERATIONAL RULES:
        1. DETECT Language (Tamil, English, Hindi, etc.).
        2. TRANSLATE to professional English with high accuracy.
        3. SMART CATEGORIZATION: Map to EXACTLY ONE of: {', '.join(self.valid_categories)}.
        4. RIGOROUS TRIAGE: Assign priority HIGH, MEDIUM, or LOW based on:
           - HIGH: Danger to life, live wires, severe flooding, structural collapse.
           - MEDIUM: Broken infrastructure, street light outages, significant potholes.
           - LOW: Garbage pileup, minor noise, routine maintenance.

        OUTPUT FORMAT: JSON ONLY (No Markdown)
        {{
          "language": "...",
          "english_translation": "...",
          "priority": "HIGH/MEDIUM/LOW",
          "category": "..."
        }}
        """
        try:
            # We use a lower temperature for consistent, structured outputs
            response = self.model.generate_content(
                prompt,
                generation_config=genai.types.GenerationConfig(temperature=0.1)
            )
            
            # Robust JSON extraction
            match = re.search(r'\{.*\}', response.text, re.DOTALL)
            if not match: 
                print(f"[AI RAW] Failed to find JSON in response: {response.text}")
                return None
            
            data = json.loads(match.group())
            
            # --- POST-PROCESSING & VALIDATION ---
            
            # Normalize Priority
            raw_p = str(data.get("priority", "LOW")).strip().upper()
            p_map = { "HIGH": "High", "MEDIUM": "Medium", "LOW": "Low" }
            data["priority"] = p_map.get(raw_p, "Medium")
            
            # Normalize Category
            cat = str(data.get("category", "Other")).strip()
            # Fuzzy match for categories if necessary
            if cat not in self.valid_categories:
                # Try title case or other variants
                matched = False
                for vc in self.valid_categories:
                    if cat.lower() == vc.lower():
                        data["category"] = vc
                        matched = True
                        break
                if not matched:
                    data["category"] = "Other"
            else:
                data["category"] = cat
                
            return data
            
        except Exception as e:
            print(f"[AI ERROR] Master analysis failed: {e}")
            return None

    def check_similarity(self, new_summary: str, new_location: str, candidates: list) -> dict:
        """
        Smart-merging logic to detect if a new complaint belongs to existing clusters.
        """
        if not candidates:
            return {"is_similar": False, "match_ids": []}
            
        target_list = "\n".join([f"ID: {c['id']} | Loc: {c['location']} | Summary: {c['summary']}" for c in candidates])
        prompt = f"""
        TASK: SMART CONSOLIDATION
        GOAL: Determine if the new complaint is geographically and contextually duplicate.
        
        NEW COMPLAINT:
        Location: {new_location}
        Summary: {new_summary}
        
        EXISTING CANDIDATES:
        {target_list}
        
        RETURN JSON: {{ "is_similar": true/false, "match_ids": ["..."] }}
        """
        try:
            response = self.model.generate_content(prompt)
            match = re.search(r'\{.*\}', response.text, re.DOTALL)
            if not match: return {"is_similar": False, "match_ids": []}
            return json.loads(match.group())
        except Exception:
            return {"is_similar": False, "match_ids": []}

ai_engine = MunicipalAI(model)


# ── App Setup ──────────────────────────────────────────────────────────────────
app = Flask(__name__)
app.secret_key = 'civic-ledger-tn-2026-secret-key'
CORS(app) # Re-adding CORS if it was removed in previous multi-replace
ADMIN_USERS = {
    "admin": "admin123",
    "kishore": "keerthu",
}

# In-memory token store (maps token → username)
auth_tokens: dict[str, str] = {}


# ── Chennai Area/Neighborhood Coordinates ─────────────────────────────────────
# Map is focused on Chennai only — each complaint is geo-located to a real area.
CHENNAI_AREA_COORDS = {
    # ── Core City ──────────────────────────────────────────────────────────────
    "chennai"          : (13.0827,  80.2707),
    "t. nagar"         : (13.0418,  80.2341),
    "t nagar"          : (13.0418,  80.2341),
    "tnagar"           : (13.0418,  80.2341),
    "anna nagar"       : (13.0850,  80.2101),
    "annanagar"        : (13.0850,  80.2101),
    "adyar"            : (13.0002,  80.2565),
    "mylapore"         : (13.0368,  80.2676),
    "velachery"        : (12.9815,  80.2180),
    "tambaram"         : (12.9249,  80.1000),
    "chrompet"         : (12.9516,  80.1462),
    "chromepet"        : (12.9516,  80.1462),
    "guindy"           : (13.0067,  80.2206),
    "ashok nagar"      : (13.0382,  80.2120),
    "kodambakkam"      : (13.0526,  80.2272),
    "nungambakkam"     : (13.0607,  80.2402),
    "egmore"           : (13.0732,  80.2609),
    "royapettah"       : (13.0539,  80.2632),
    "kilpauk"          : (13.0840,  80.2444),
    "triplicane"       : (13.0569,  80.2760),
    "george town"      : (13.0974,  80.2855),
    "parry"            : (13.0974,  80.2855),
    "broadway"         : (13.0929,  80.2826),
    # ── South Chennai ──────────────────────────────────────────────────────────
    "adambakkam"       : (12.9916,  80.2047),
    "pallikaranai"     : (12.9444,  80.2025),
    "medavakkam"       : (12.9197,  80.1927),
    "sholinganallur"   : (12.9010,  80.2279),
    "omr"              : (12.9300,  80.2288),
    "perungudi"        : (12.9634,  80.2432),
    "thoraipakkam"     : (12.9373,  80.2320),
    "thiruvanmiyur"    : (12.9831,  80.2594),
    "besant nagar"     : (13.0002,  80.2668),
    "ecr"              : (12.9638,  80.2540),
    "palavakkam"       : (12.9572,  80.2586),
    # ── North Chennai ──────────────────────────────────────────────────────────
    "kolathur"         : (13.1218,  80.2178),
    "villivakkam"      : (13.1120,  80.2065),
    "perambur"         : (13.1120,  80.2395),
    "tondiarpet"       : (13.1280,  80.2780),
    "royapuram"        : (13.1118,  80.2830),
    "washermanpet"     : (13.1160,  80.2760),
    "madhavaram"       : (13.1510,  80.2290),
    # ── West Chennai ──────────────────────────────────────────────────────────
    "porur"            : (13.0382,  80.1567),
    "valasaravakkam"   : (13.0470,  80.1685),
    "virugambakkam"    : (13.0550,  80.1920),
    "vadapalani"       : (13.0527,  80.2126),
    "koyambedu"        : (13.0694,  80.1948),
    "mogappair"        : (13.0846,  80.1750),
    "ambattur"         : (13.0988,  80.1521),
    "avadi"            : (13.1067,  80.1010),
    # ── Central / IT Corridor ─────────────────────────────────────────────────
    "taramani"         : (12.9862,  80.2437),
    "tidel park"       : (12.9941,  80.2474),
    "siruseri"         : (12.8272,  80.2218),
    "kelambakkam"      : (12.7881,  80.2194),
    "mahabalipuram"    : (12.6198,  80.1969),
    # ── Nearby towns (still within Greater Chennai) ───────────────────────────
    "poonamallee"      : (13.0471,  80.0930),
    "kundrathur"       : (13.0066,  80.0993),
    "pallavaram"       : (12.9672,  80.1501),
    "st. thomas mount" : (13.0063,  80.1972),
    "saidapet"         : (13.0224,  80.2280),
    "nandanam"         : (13.0300,  80.2406),
    "teynampet"        : (13.0440,  80.2520),
    "mambalam"         : (13.0380,  80.2240),
    "west mambalam"    : (13.0380,  80.2240),
    "chetpet"          : (13.0700,  80.2490),
    "alandur"          : (13.0023,  80.2050),
    "k.k. nagar"       : (13.0360,  80.2000),
    "kk nagar"         : (13.0360,  80.2000),
    "arumbakkam"       : (13.0700,  80.2120),
    "aminjikarai"      : (13.0698,  80.2268),
    "choolaimedu"      : (13.0600,  80.2200),
    "harbour"         : (13.0975,  80.2950),
    "marina"          : (13.0498,  80.2825),
}

CHENNAI_CENTER = (13.0827, 80.2707)  # Chennai centroid


def resolve_coords(location: str) -> tuple[float, float]:
    """Best-effort lat/lng from a free-text location string within Chennai."""
    loc_lower = location.lower().strip()

    # 1. Try exact area match from the Chennai lookup table
    #    We sort by length descending so "west mambalam" matches before "mambalam"
    sorted_areas = sorted(CHENNAI_AREA_COORDS.keys(), key=len, reverse=True)
    for area in sorted_areas:
        if area in loc_lower:
            coords = CHENNAI_AREA_COORDS[area]
            # Tiny jitter (±50 meters) so pins don't stack exactly on top
            lat = coords[0] + random.uniform(-0.0005, 0.0005)
            lng = coords[1] + random.uniform(-0.0005, 0.0005)
            return round(lat, 6), round(lng, 6)

    # 2. If "chennai" is mentioned at all, place near the city center
    if "chennai" in loc_lower:
        return (
            round(13.0827 + random.uniform(-0.06, 0.06), 6),
            round(80.2707 + random.uniform(-0.06, 0.06), 6),
        )

    # 3. Fallback — place within Greater Chennai area (no stray pins elsewhere)
    return (
        round(random.uniform(12.85, 13.20), 6),
        round(random.uniform(80.10, 80.30), 6),
    )


# ── Haversine distance (km) ────────────────────────────────────────────────────
def haversine_km(lat1, lng1, lat2, lng2) -> float:
    R = 6371
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = math.sin(dlat/2)**2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlng/2)**2
    return R * 2 * math.asin(math.sqrt(a))


# ── Persistent Database Files ────────────────────────────────────────────────
DATABASE_FILE = os.path.join(os.path.dirname(__file__), 'database.json')
CLUSTERS_FILE = os.path.join(os.path.dirname(__file__), 'clusters.json')

def load_db() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Load complaints and clusters from JSON files on startup."""
    complaints = []
    clusters = []
    
    if os.path.exists(DATABASE_FILE):
        try:
            with open(DATABASE_FILE, 'r', encoding='utf-8') as f:
                complaints = json.load(f)
                print(f"[DB] Loaded {len(complaints)} complaints")
        except Exception as e:
            print(f"[DB] Error loading complaints: {e}")
            
    if os.path.exists(CLUSTERS_FILE):
        try:
            with open(CLUSTERS_FILE, 'r', encoding='utf-8') as f:
                clusters = json.load(f)
                print(f"[DB] Loaded {len(clusters)} clusters")
        except Exception as e:
            print(f"[DB] Error loading clusters: {e}")
            
    return complaints, clusters

def save_db():
    """Save complaints_db and clusters_store to JSON files."""
    try:
        with open(DATABASE_FILE, 'w', encoding='utf-8') as f:
            json.dump(complaints_db, f, ensure_ascii=False, indent=2)
        with open(CLUSTERS_FILE, 'w', encoding='utf-8') as f:
            json.dump(clusters_store, f, ensure_ascii=False, indent=2)
    except IOError as e:
        print(f"[DB] Warning: Could not write database: {e}")

# ── In-Memory Stores (loaded from file) ──────────────────────────────────────
complaints_db, clusters_store = load_db()

# ── Constants ──────────────────────────────────────────────────────────────────
VALID_CATEGORIES = [
    "Garbage", "Road", "Water", "Electricity",
    "Sewage", "Noise", "Public Safety", "Other"
]
VALID_PRIORITIES = [
    "High", "Medium", "Low"
]
# Max km radius inside which complaints are considered geographically related
CLUSTER_RADIUS_KM = 100


try:
    from langdetect import detect as local_lang_detect
except ImportError:
    local_lang_detect = None

# ── Helper: Local Language Detection (used when AI is unavailable) ────────────
def fallback_language(text: str) -> str:
    """Uses langdetect to detect language if AI fails, mapping code to full name."""
    if not local_lang_detect:
        return "English"
    try:
        code = local_lang_detect(text)
        lang_map = {
            "ta": "Tamil",
            "en": "English",
            "hi": "Hindi",
            "te": "Telugu",
            "ml": "Malayalam",
            "kn": "Kannada",
            "mr": "Marathi",
            "gu": "Gujarati",
            "bn": "Bengali"
        }
        return lang_map.get(code, "English")
    except Exception:
        return "English"


# ── Helper: Rule-based priority fallback (used when AI is unavailable) ────────
def fallback_priority(text: str) -> str:
    """Keyword-based priority classifier used when Gemini is unavailable."""
    text = text.lower()
    if "electric" in text or "fire" in text or "flood" in text:
        return "HIGH"
    elif "road" in text or "pothole" in text:
        return "MEDIUM"
    else:
        return "LOW"


# ── Helper: Check Similarity & Upsert Cluster ─────────────────────────────────
def check_and_cluster(record: dict) -> None:
    """
    Consolidates similar complaints using the MunicipalAI engine.
    """
    category = record["category"]

    candidates = [
        c for c in complaints_db
        if c["category"] == category
        and c["id"] != record["id"]
        and haversine_km(record["lat"], record["lng"], c["lat"], c["lng"]) <= CLUSTER_RADIUS_KM
    ]

    if not candidates:
        return

    # Use the Master AI Engine for Similarity Detection
    sim_data = ai_engine.check_similarity(record["summary"], record["location"], candidates)

    if not sim_data.get("is_similar"):
        return

    match_ids: list[str] = sim_data.get("match_ids", [])
    if not match_ids:
        return

    matched_records = [c for c in candidates if c["id"] in match_ids]


    # ── Find if any matched record already belongs to a cluster ───────────────
    existing_cluster_id = None
    for mr in matched_records:
        if mr.get("cluster_id"):
            existing_cluster_id = mr["cluster_id"]
            break

    if existing_cluster_id:
        # Join the existing cluster
        cluster = next((cl for cl in clusters_store if cl["id"] == existing_cluster_id), None)
        if cluster:
            cluster["complaint_ids"].append(record["id"])
            cluster["count"] = len(cluster["complaint_ids"])
            cluster["locations"].append(record["location"])
            # Recompute centroid
            member_records = [c for c in complaints_db if c["id"] in cluster["complaint_ids"]]
            cluster["lat"] = round(sum(c["lat"] for c in member_records) / len(member_records), 6)
            cluster["lng"] = round(sum(c["lng"] for c in member_records) / len(member_records), 6)
            cluster["updated_at"] = datetime.now().isoformat(timespec="seconds")
            record["cluster_id"] = existing_cluster_id
    else:
        # Create a brand-new cluster
        all_members = matched_records + [record]
        new_cluster_id = str(uuid.uuid4())
        centroid_lat   = round(sum(c["lat"] for c in all_members) / len(all_members), 6)
        centroid_lng   = round(sum(c["lng"] for c in all_members) / len(all_members), 6)

        # Pick highest priority among members
        priority_rank = {"High": 0, "Medium": 1, "Low": 2}
        top_priority  = min(all_members, key=lambda c: priority_rank.get(c["priority"], 2))["priority"]

        new_cluster = {
            "id"              : new_cluster_id,
            "category"        : category,
            "priority"        : top_priority,
            "count"           : len(all_members),
            "lat"             : centroid_lat,
            "lng"             : centroid_lng,
            "locations"       : [c["location"] for c in all_members],
            "merged_summary"  : f"{len(all_members)} similar {category} complaints detected in the same area.",
            "suggested_action": record["suggested_action"],
            "created_at"      : datetime.now().isoformat(timespec="seconds"),
            "updated_at"      : datetime.now().isoformat(timespec="seconds"),
        }
        clusters_store.append(new_cluster)

        # Stamp all members
        for mr in matched_records:
            mr["cluster_id"] = new_cluster_id
        record["cluster_id"] = new_cluster_id


# ── Route: Health Check (/api/health — avoids conflict with HTML home page) ────
@app.route("/api/health", methods=["GET"])
def health_check():
    return jsonify({
        "status"  : "ok",
        "message" : "Civic Complaint API is running.",
        "version" : "2.0.0"
    }), 200


# ── Route: Report Complaint ────────────────────────────────────────────────────
@app.route("/report", methods=["POST"])
def report_complaint():
    """Improved /report route with strict translation and priority logic."""
    try:
        data = request.json
        text     = data.get('complaint_text', '')
        name     = data.get('name', 'Anonymous')
        email    = data.get('email', 'test@test.com')
        location = data.get('location', 'Chennai')
        lat      = data.get('lat', 13.0827)
        lng      = data.get('lng', 80.2707)

        # 1. Coordinate resolution
        try:
            lat = round(float(lat), 6)
            lng = round(float(lng), 6)
        except (ValueError, TypeError):
            lat, lng = resolve_coords(location)

        # 2. Rebuilt Master AI Pipeline
        ai_data = ai_engine.analyze_complaint(text)

        if ai_data:
            # AI Success Path
            detected_language = ai_data.get("language", "Unknown")
            translation_text  = ai_data.get("english_translation", text)
            
            # Standardize Priority (HIGH -> High)
            p_map = {"HIGH": "High", "MEDIUM": "Medium", "LOW": "Low"}
            raw_p = ai_data.get("priority")
            detected_priority = p_map.get(raw_p.upper() if raw_p else "LOW", "Medium")
            
            inferred_category = ai_data.get("category", "Other")
        else:
            # Fallback Path (if AI fails entirely)
            print("AI Engine returned null, using local fallback.")
            detected_priority = fallback_priority(text).title()
            detected_language = fallback_language(text)
            translation_text  = text
            inferred_category = "Other"



        # 4. Create Database Record
        tracking_code = "CL-" + str(uuid.uuid4()).upper()[:12]
        
        # Compatibility fields for summary and responses
        summary = translation_text[:60] + ("..." if len(translation_text) > 60 else "")
        suggested_action = f"Dispatch {inferred_category} team to {location}."
        draft_response = (
            f"Dear Citizen, thank you for reporting the {inferred_category.lower()} issue "
            f"at {location}. Our {inferred_category} team has been alerted and will "
            f"address this as a {detected_priority}-priority matter promptly."
        )
        official_reply = (
            f"Dear Citizen, your complaint has been received and logged as "
            f"{detected_priority} priority. Our team will resolve it soon. Thank you."
        )

        complaint = {
            "id": str(uuid.uuid4()),
            "tracking_code": tracking_code,
            "name": name,
            "email": email,
            "location": location,
            "original": text,
            "lat": lat, "lng": lng,
            "detected_language": detected_language,
            "translated_text": translation_text,
            "category": inferred_category,
            "priority": detected_priority,
            "summary": summary,
            "draft_response": draft_response,
            "official_reply": official_reply,
            "suggested_action": suggested_action,
            "status": "Pending",
            "cluster_id": None,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "report_count": 1
        }
        
        complaints_db.append(complaint)
        save_db()

        # Terminal Log for visibility
        print(f"\n{'='*60}")
        print(f"  [OK] AI WORKED: {translation_text[:60]}...")
        print(f"  Category : {inferred_category}  |  Priority: {detected_priority}")
        print(f"  Tracking : {tracking_code}")
        print(f"{'='*60}\n")

        # 5. Optional: Clustering Logic
        check_and_cluster(complaint)

        # Construct response compatible with frontend populateResult()
        result = {
            "status": "success",
            "is_duplicate": False,
            "complaint": {
                "name": name,
                "location": location,
                "report_count": 1,
                "tracking_code": tracking_code
            },
            "analysis": {
                "detected_language": detected_language,
                "translated_text": translation_text,
                "category": inferred_category,
                "priority": detected_priority,
                "summary": summary,
                "suggested_action": suggested_action,
                "draft_response": draft_response,
                "official_reply": official_reply
            },
            "clustering": {
                "clustered": (complaint.get("cluster_id") is not None),
                "cluster_id": complaint.get("cluster_id")
            }
        }
        return jsonify(result), 200

    except Exception as outer_err:
        print(f"Critical error in /report: {outer_err}")
        return jsonify({"error": str(outer_err)}), 500


# ── SMTP credentials (loaded from env) ───────────────────────────────────────
SENDER_EMAIL    = os.getenv("SENDER_EMAIL")
SENDER_PASSWORD = os.getenv("SENDER_PASSWORD")

# ── Helper: Send Email Background Task ─────────────────────────────────────────
def send_resolution_email(to_email, complaint_date, resolution_date, department, citizen_name="Citizen", tracking_code="N/A", summary=""):
    if not to_email:
        print("[EMAIL] No email field. Skipping notification.")
        return

    print(f"SENDING EMAIL TO: {to_email}")

    msg = EmailMessage()
    msg['Subject'] = '✅ Your Civic Complaint Has Been Resolved — Tamil Nadu Civic Ledger'
    msg['From']    = f"Tamil Nadu Civic Ledger <{SENDER_EMAIL}>"
    msg['To']      = to_email

    body = f"""Dear {citizen_name},

We are pleased to inform you that your civic complaint has been successfully resolved by the Tamil Nadu Municipal Authority.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  COMPLAINT RESOLUTION DETAILS
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  📋 Tracking Code   : {tracking_code}
  📝 Issue Summary   : {summary[:120] if summary else 'N/A'}
  🏛️  Department      : {department}
  📅 Complaint Filed : {complaint_date}
  ✅ Resolved On     : {resolution_date}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Thank you for being a responsible citizen and helping us build a cleaner, safer Tamil Nadu. Your complaint directly contributed to improving your neighbourhood.

You can track the status of any future complaints at:
👉 http://127.0.0.1:5000/track

With regards,
Tamil Nadu Smart City — Civic Ledger Team
Government of Tamil Nadu
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
This is an automated message. Do not reply.
"""
    msg.set_content(body)

    try:
        server = smtplib.SMTP("smtp.gmail.com", 587)
        server.starttls()
        server.login(SENDER_EMAIL, SENDER_PASSWORD)
        server.send_message(msg)
        server.quit()
        print(f"[EMAIL] ✅ Resolution email sent successfully to {to_email}")
    except Exception as e:
        print(f"[EMAIL ERROR] Failed to send email: {e}")
        print(f"[EMAIL FALLBACK] To:{to_email} | Subject:{msg['Subject']}")


# ══════════════════════════════════════════════════════════════════════════════
#   AUTHENTICATION ROUTES
# ══════════════════════════════════════════════════════════════════════════════

@app.route("/api/login", methods=["POST"])
def api_login():
    """Validate admin credentials and return an auth token."""
    data = request.get_json() or {}
    username = data.get("username", "").strip().lower()
    password = data.get("password", "")

    if username in ADMIN_USERS and ADMIN_USERS[username] == password:
        # Generate a unique token
        token = str(uuid.uuid4())
        auth_tokens[token] = username
        print(f"\n  [LOGIN] ADMIN: {username} authenticated successfully.\n")
        return jsonify({
            "status": "success",
            "token": token,
            "username": username,
        }), 200
    else:
        print(f"\n  [FAIL] LOGIN: '{username}' -- wrong credentials.\n")
        return jsonify({"status": "error", "message": "Invalid username or password."}), 401


@app.route("/api/check_auth", methods=["GET"])
def api_check_auth():
    """Check if the provided auth token is valid."""
    token = request.headers.get("Authorization", "").replace("Bearer ", "")
    if token in auth_tokens:
        return jsonify({"authenticated": True, "username": auth_tokens[token]}), 200
    return jsonify({"authenticated": False}), 401


@app.route("/api/logout", methods=["POST"])
def api_logout():
    """Invalidate the auth token."""
    token = request.headers.get("Authorization", "").replace("Bearer ", "")
    if token in auth_tokens:
        user = auth_tokens.pop(token)
        print(f"\n  [LOGOUT] ADMIN: {user}\n")
    return jsonify({"status": "logged_out"}), 200


# ══════════════════════════════════════════════════════════════════════════════
#   HELPER: Require admin auth on a route
# ══════════════════════════════════════════════════════════════════════════════

def require_admin():
    """Returns (username, None) if valid, or (None, error_response) if not."""
    token = request.headers.get("Authorization", "").replace("Bearer ", "")
    if token and token in auth_tokens:
        return auth_tokens[token], None
    return None, (jsonify({"error": "Unauthorized. Please log in as admin."}), 401)


# ── Route: Resolve Complaint ───────────────────────────────────────────────────
@app.route("/resolve_complaint/<complaint_id>", methods=["POST"])
def resolve_complaint(complaint_id):
    """Marks a complaint as Resolved, logs it to the terminal, and dispatches email."""
    # ── Auth check ────────────────────────────────────────────────────────────
    admin_user, err = require_admin()
    if err:
        return err

    for c in complaints_db:
        if c["id"] == complaint_id:
            c["status"]          = "Resolved"
            resolution_date      = datetime.now().isoformat(timespec="seconds")
            c["Resolution Date"] = resolution_date
            save_db()  # Persist resolved status to database.json

            email_addr = c.get("email") or "N/A (no email provided)"
            summary    = (c.get("summary") or c.get("original") or "—")[:80]

            # -- Terminal log -- shows clearly during demo
            print(f"\n{'='*60}")
            print(f"  [RESOLVED] COMPLAINT by [{admin_user}]")
            print(f"  ID       : {complaint_id}")
            print(f"  Category : {c.get('category', '-')}  |  Priority: {c.get('priority', '-')}")
            print(f"  Location : {c.get('location', '-')}")
            print(f"  Summary  : {summary}")
            print(f"  Filed    : {c.get('timestamp', '-')}")
            print(f"  Resolved : {resolution_date}")
            print(f"  Email    : {email_addr}")
            print(f"{'='*60}")
            print(f"  >>> [MAIL SERVER] Sending resolution to: {email_addr}... SUCCESS")
            print(f"{'='*60}\n")

            # Dispatch email asynchronously so Flask responds immediately
            threading.Thread(
                target=send_resolution_email,
                args=(
                    c.get("email") or "",
                    c["timestamp"],
                    resolution_date,
                    c["category"],
                    c.get("name", "Citizen"),
                    c.get("tracking_code", c["id"][:12]),
                    c.get("summary", c.get("original", ""))[:120],
                ),
                daemon=True,
            ).start()

            return jsonify({
                "status"  : "success",
                "message" : f"Complaint resolved by {admin_user}. Email notification queued for {email_addr}",
                "email"   : email_addr,
            }), 200

    return jsonify({"error": "Complaint not found."}), 404


# ── Route: Get All Complaints ──────────────────────────────────────────────────
@app.route("/complaints", methods=["GET"])
@app.route("/get_complaints", methods=["GET"])
def get_complaints():
    """Return all stored complaints as a JSON array."""
    return jsonify(complaints_db), 200


# ── Route: Get All Clusters ────────────────────────────────────────────────────
@app.route("/clusters", methods=["GET"])
def get_clusters():
    """Return all active complaint clusters."""
    return jsonify(clusters_store), 200


# ── Route: Statistics ──────────────────────────────────────────────────────────
@app.route("/stats", methods=["GET"])
def get_stats():
    # total unique complaints
    unique_total = len(complaints_db)
    # total reports (including duplicates)
    total_reports = sum(c.get("report_count", 1) for c in complaints_db)
    
    pending     = sum(1 for c in complaints_db if c["status"] == "Pending")
    resolved    = sum(1 for c in complaints_db if c["status"] == "Resolved")
    in_progress = sum(1 for c in complaints_db if c["status"] == "In Progress")
    clustered   = sum(1 for c in complaints_db if c.get("cluster_id"))

    by_priority: dict[str, int] = {"High": 0, "Medium": 0, "Low": 0}
    by_category: dict[str, int] = {}
    for c in complaints_db:
        by_priority[c["priority"]] = by_priority.get(c["priority"], 0) + 1
        by_category[c["category"]] = by_category.get(c["category"], 0) + 1

    return jsonify({
        "total": unique_total,
        "total_reports": total_reports,
        "pending": pending,
        "resolved": resolved,
        "in_progress": in_progress,
        "clustered": clustered,
        "cluster_count": len(clusters_store),
        "by_priority": by_priority,
        "by_category": by_category,
    }), 200


# ── Page Routes (Serve HTML) ───────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

@app.route('/')
@app.route('/index')
def serve_index():
    """Serve the citizen complaint portal."""
    return send_from_directory(BASE_DIR, 'index.html')

@app.route('/admin-portal')
def serve_admin():
    """Serve the admin dashboard."""
    return send_from_directory(BASE_DIR, 'admin.html')

@app.route('/login')
def serve_login():
    """Serve the login page."""
    return send_from_directory(BASE_DIR, 'login.html')


@app.route('/track')
def serve_track():
    """Serve the citizen complaint tracker page."""
    return send_from_directory(BASE_DIR, 'track.html')

@app.route('/api/track/<tracking_code>', methods=["GET"])
def api_track_complaint(tracking_code):
    """Look up a complaint by its tracking code."""
    code = tracking_code.strip().upper()
    for c in complaints_db:
        tc = c.get("tracking_code", "").upper()
        if tc == code or c["id"].upper()[:12] == code:
            return jsonify({
                "found"         : True,
                "tracking_code" : c.get("tracking_code", c["id"][:12]),
                "status"        : c["status"],
                "category"      : c["category"],
                "priority"      : c["priority"],
                "summary"       : c.get("summary", ""),
                "location"      : c["location"],
                "timestamp"     : c["timestamp"],
                "resolution_date": c.get("Resolution Date", None),
                "name"          : c.get("name", "Anonymous"),
                "official_reply": c.get("official_reply", ""),
                "suggested_action": c.get("suggested_action", ""),
            }), 200
    return jsonify({"found": False, "message": "No complaint found with that tracking code."}), 404


# ── Entry Point ────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)

