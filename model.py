"""Dataset validation and transparent, deterministic entity extraction."""
from __future__ import annotations
import hashlib, json, re, unicodedata
from pathlib import Path
from urllib.parse import urlsplit, parse_qs, urlencode

LIST_URL = "https://www.tn.gov.in/scheme_list.php?dep_id=Mg=="
DATA_DIR = Path(__file__).resolve().parent / "data"
FIELDS = ("name","department","district","organisation","associated_scheme",
          "sponsor","funding","beneficiaries","benefit_type","income","age_from",
          "age_to","community","how_to_apply","introduced_on","validity",
          "description","scheme_type")
DISTRICTS = {
    "Ariyalur": ["ariyalur"], "Chengalpattu": ["chengalpattu","chengalpet"],
    "Chennai": ["chennai"], "Coimbatore": ["coimbatore","kovai"],
    "Cuddalore": ["cuddalore"], "Dharmapuri": ["dharmapuri"],
    "Dindigul": ["dindigul"], "Erode": ["erode"], "Kallakurichi": ["kallakurichi"],
    "Kancheepuram": ["kancheepuram","kanchipuram"], "Kanniyakumari": ["kanniyakumari","kanyakumari"],
    "Karur": ["karur"], "Krishnagiri": ["krishnagiri"], "Madurai": ["madurai"],
    "Mayiladuthurai": ["mayiladuthurai"], "Nagapattinam": ["nagapattinam"],
    "Namakkal": ["namakkal"], "Nilgiris": ["nilgiris"], "Perambalur": ["perambalur"],
    "Pudukkottai": ["pudukkottai","pudukottai"], "Ramanathapuram": ["ramanathapuram"],
    "Ranipet": ["ranipet"], "Salem": ["salem"], "Sivagangai": ["sivagangai","sivaganga"],
    "Tenkasi": ["tenkasi"], "Thanjavur": ["thanjavur","tanjore"],
    "Theni": ["theni"], "Thoothukudi": ["thoothukudi","tuticorin"],
    "Tiruchirappalli": ["tiruchirappalli","trichy","tiruchi","trichirappalli"],
    "Tirunelveli": ["tirunelveli"], "Tirupathur": ["tirupathur","tirupattur"],
    "Tiruppur": ["tiruppur","tirupur"], "Tiruvallur": ["tiruvallur","thiruvallur"],
    "Tiruvannamalai": ["tiruvannamalai","thiruvannamalai"],
    "Tiruvarur": ["tiruvarur","thiruvarur"], "Vellore": ["vellore"],
    "Viluppuram": ["viluppuram","villupuram"], "Virudhunagar": ["virudhunagar"]}
CROPS = {"Maize":["maize","corn"],"Pulses":["pulse","pulses"],"Paddy":["paddy","rice"],
         "Millets":["millet","millets"],"Oilseeds":["oilseed","oilseeds","oil seed","oil seeds"],
         "Oil palm":["oil palm","oilpalm"],"Groundnut":["groundnut","groundnuts","peanut","peanuts"],
         "Gingelly":["gingelly","sesame"],"Sunflower":["sunflower"],"Cotton":["cotton"],
         "Coconut":["coconut","coconuts"],"Sugarcane":["sugarcane","sugar cane"],
         "Banana":["banana","bananas"],"Vegetables":["vegetable","vegetables"],
         "Mango":["mango","mangoes"],"Turmeric":["turmeric"],"Tea":["tea"],
         "Chilli":["chilli","chillies","chili"]}
GROUPS = {"Small or marginal farmers":["small farmers","marginal farmers","small/marginal farmers",
          "small or marginal farmers","small and marginal farmers"],
          "Women farmers":["women farmers","woman farmer","farm women","women groups","women farmer"],
          "SC/ST":["sc/st","sc and st","scheduled caste","scheduled tribe"],
          "Self-help groups":["self help groups","self-help groups","shg","shgs"],
          "Agricultural labourers":["agricultural labourers","agricultural laborers"]}
BENEFITS = {"Subsidy":["subsidy","subsidies"],"Grants":["grant","grants"],
            "Incentives":["incentive","incentives"],"Loan":["loan","loans"],
            "Scholarship":["scholarship","scholarships"]}

def clean(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()

def norm(value):
    return unicodedata.normalize("NFKC", clean(value)).casefold()

def has_phrase(text, phrase):
    return bool(re.search(r"(?<!\w)"+re.escape(norm(phrase))+r"(?!\w)", norm(text)))

def mentions(text, dictionary):
    return [name for name, aliases in dictionary.items()
            if any(has_phrase(text, a) for a in [name, *aliases])]

def source_url(url):
    p = urlsplit(url)
    if (p.scheme not in {"http","https"} or p.hostname not in {"www.tn.gov.in","tn.gov.in"}
            or p.username or p.password or p.path != "/scheme_details.php"):
        raise ValueError(f"Not an official scheme-detail URL: {url}")
    ids = parse_qs(p.query).get("id", [])
    if len(ids)!=1 or not re.fullmatch(r"[A-Za-z0-9+/=]+", ids[0]):
        raise ValueError(f"Invalid detail id: {url}")
    return "https://www.tn.gov.in/scheme_details.php?"+urlencode({"id":ids[0]})

def split_values(value):
    return list(dict.fromkeys(v for v in (clean(x) for x in re.split(r"[,;\n]", value)) if v))

def enrich(record):
    """Edges describe explicit mentions, not proof of eligibility."""
    result = {f:clean(record.get(f)) for f in FIELDS}
    result["source_url"] = source_url(record["source_url"])
    result["source_kind"] = clean(record.get("source_kind", "official page"))
    result["retrieved_at"] = clean(record.get("retrieved_at"))
    result["attachments"] = list(dict.fromkeys(record.get("attachments", [])))
    result["departments"] = [result["department"]] if result["department"] else []
    result["beneficiary_groups"] = split_values(result["beneficiaries"])
    result["benefit_types"] = split_values(result["benefit_type"])
    result["sponsors"] = split_values(result["sponsor"])
    text = " ".join(result[k] for k in ("name","description","associated_scheme","funding"))
    # District mentions are taken from district/description, not contact-office addresses.
    result["districts"] = mentions(result["district"]+" "+result["description"], DISTRICTS)
    result["crops"] = mentions(text, CROPS)
    result["mentioned_groups"] = mentions(result["beneficiaries"]+" "+result["description"]+" "+result["funding"], GROUPS)
    result["application_routes"] = [result["how_to_apply"]] if result["how_to_apply"] else []
    result["associated_schemes"] = [result["associated_scheme"]] if result["associated_scheme"] else []
    if not result["name"] or not result["department"]:
        raise ValueError("Missing scheme name or department")
    return result

def load_dataset(path):
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw.get("records"), list) or not raw["records"]:
        raise ValueError("Dataset is empty; no graph will be created.")
    records = [enrich(record) for record in raw["records"]]
    if len({r["source_url"] for r in records}) != len(records):
        raise ValueError("Duplicate detail URL in dataset")
    meta = raw.get("metadata", {})
    if not meta.get("title") or not meta.get("coverage"):
        raise ValueError("Missing dataset title or coverage metadata")
    digest = hashlib.sha256(json.dumps(raw, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return dict(meta, id="tn-"+digest[:16], count=len(records)), records

# Internal labels are isolated from other experiments in the user's Neo4j DB.
RELATIONS = {
    "departments": ("TNDepartment","ADMINISTERED_BY"),
    "beneficiary_groups": ("TNBeneficiary","TARGETS"),
    "benefit_types": ("TNBenefitType","PROVIDES"),
    "districts": ("TNDistrict","MENTIONS_DISTRICT"),
    "crops": ("TNCrop","MENTIONS_CROP"),
    "mentioned_groups": ("TNGroup","MENTIONS_GROUP"),
    "sponsors": ("TNSponsor","SPONSORED_BY"),
    "application_routes": ("TNApplicationRoute","APPLY_THROUGH"),
    "associated_schemes": ("TNAssociatedScheme","ASSOCIATED_WITH")
}
