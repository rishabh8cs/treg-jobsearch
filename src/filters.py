"""India check, dedupe key and service-firm rules. No network."""
import re
from datetime import datetime, timezone

MAX_AGE_DAYS = 3
DATE_FIELDS = ("first_published", "createdAt", "publishedAt", "releasedDate", "published_on", "date_posted",
               "postedDate", "posted_date", "date")

ALIASES = {"gurgaon": "gurugram", "bangalore": "bengaluru", "new delhi": "delhi", "bombay": "mumbai"}
NCR = ("gurugram", "gurgaon", "delhi", "noida", "faridabad", "ghaziabad", "national capital region", " ncr")
CITIES = {"gurugram", "gurgaon", "noida", "delhi", "new delhi", "delhi ncr", "greater delhi area", "faridabad",
          "ghaziabad", "greater noida", "bengaluru", "bangalore", "greater bengaluru area", "hyderabad",
          "pune", "pune/pimpri-chinchwad area", "mumbai", "mumbai metropolitan region", "chennai", "kolkata",
          "ahmedabad", "jaipur", "chandigarh", "kochi", "indore", "coimbatore"}
STATES = {"haryana", "uttar pradesh", "karnataka", "maharashtra", "telangana", "tamil nadu", "west bengal",
          "gujarat", "rajasthan", "kerala", "madhya pradesh", "punjab"}
FIRMS = ("tcs", "tata consultancy", "infosys", "wipro", "hcl", "hcltech", "tech mahindra", "cognizant",
         "capgemini", "accenture", "deloitte", "kpmg", "ey", "ernst young", "pwc", "ltimindtree", "mindtree",
         "mphasis", "genpact", "persistent systems", "hexaware", "coforge", "ibm consulting", "epam", "globant",
         "nagarro", "thoughtworks", "publicis sapient", "virtusa", "zensar", "birlasoft", "sopra", "ntt data",
         "dxc", "turing", "quess", "teamlease", "randstad", "michael page", "xebia", "tiger analytics",
         "fractal", "mu sigma", "exl", "wns", "bairesdev", "tp", "teleperformance", "aivar", "techcarrot")
NAME_WORDS = ("consulting", "consultancy", "consultants", "staffing", "recruiting", "recruitment",
              "recruiters", "manpower", "outsourcing")
INDUSTRIES = {"it services and it consulting", "business consulting and services", "staffing and recruiting",
              "outsourcing and offshoring consulting"}
PHRASES = ("our client is", "our client, ", "on behalf of our client", "hiring for our client", "one of our clients")
SUFFIXES = r"\b(pvt|private|limited|ltd|inc|llc|llp|technologies|india)\b"

def clean(text):
    return " ".join(re.sub(r"[^a-z0-9+#]+", " ", (text or "").lower()).split())

def posted(row):
    """The posting date of a source row as YYYY-MM-DD, or None."""
    value = next((row.get(f) for f in DATE_FIELDS if row.get(f)), None)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, timezone.utc).date().isoformat()
    found = re.match(r"\d{4}-\d{2}-\d{2}", str(value or ""))
    return found.group(0) if found else None

def city(location):
    first = (location or "").split(",")[0].strip().lower()
    return ALIASES.get(first, first)

def is_india(location):
    text = (location or "").lower()
    if re.search(r"\bindia\b", text):
        return True
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if parts:
        parts[0] = re.sub(r"^greater | area$", "", parts[0]) if parts[0].startswith("greater ") else parts[0]
    if not parts or parts[0] not in CITIES:
        return False
    return len(parts) == 1 or any(p in STATES for p in parts[1:])

def is_ncr(location):
    text = " " + (location or "").lower()
    return any(name in text for name in NCR)

TIERS = ("Gurugram", "Delhi NCR", "Other locations")  # priority order

def tier(location):
    text = (location or "").lower()
    if "gurugram" in text or "gurgaon" in text:
        return 0
    return 1 if is_ncr(location) else 2

def dedupe_key(company, title, location):
    name = " ".join(re.sub(SUFFIXES, " ", clean(company)).split()) or clean(company)
    return f"{name}|{clean(title)}|{city(location)}"

def service_reason(company, industries=(), description=""):
    name = f" {clean(company)} "
    if any(f" {f} " in name for f in FIRMS):
        return "service or consulting firm (name list)"
    if any(f" {w} " in name for w in NAME_WORDS):
        return "service or consulting firm (name)"
    hit = next((i for i in industries if i and i.lower() in INDUSTRIES), None)
    if hit:
        return f"service or consulting firm (industry: {hit})"
    if any(p in (description or "").lower() for p in PHRASES):
        return "staffing or client role (description)"
    return None
