"""Generate the Phase 2/3 test set (listings, broker sheet, planted owner pairs, call transcripts). All data invented.

Run from the repo root: python3 -I samples/gen_phase23.py samples/phase23
"""
import csv, json, random, sys
from pathlib import Path

random.seed(2311)
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "samples/phase23")
OUT.mkdir(parents=True, exist_ok=True)
LABEL = "P23"
FIELDS = ["apn", "street", "city", "state", "zip", "property_type", "building_sf", "year_built", "owner_name",
          "owner_mail_street", "owner_mail_city", "owner_mail_state", "owner_mail_zip", "owner_phone"]
LEASE = ["tenant_name", "lease_end"]
COUNTY = dict(zip(["APN", "SITUS_ADDRESS", "SITUS_CITY", "SITUS_STATE", "SITUS_ZIP", "USE_CODE", "BLDG_SQFT",
                   "YR_BUILT", "OWNER_NAME", "MAIL_ADDRESS", "MAIL_CITY", "MAIL_STATE", "MAIL_ZIP", "OWNER_PHONE"], FIELDS))
OWNER_FIELDS = FIELDS[8:]

county = [{COUNTY[k]: v for k, v in r.items()} for r in csv.DictReader(open("samples/county-records.csv"))]
leased = {r["Property__r.APN__c"] for r in csv.DictReader(open("samples/leases.csv"))}
pool = [r for r in county if r["owner_name"] and r["owner_mail_street"] and r["apn"] not in leased
        and r["property_type"] in ("Office", "Retail", "Industrial", "Multifamily", "Land", "Other")]
seen, existing = set(), []
for r in random.sample(pool, len(pool)):
    if r["apn"] not in seen:
        seen.add(r["apn"])
        existing.append(dict(r))
    if len(existing) == 30:
        break

def variant(name):
    """A different spelling that must clean to the same owner key."""
    for old, new in ((" LLC", ", L.L.C."), (" Inc", ", Inc."), (" LP", ", L.P."), (" Land Trust", "  Land Trust")):
        if name.endswith(old):
            return name[: -len(old)] + new
    return name.upper()

variants = []
for i, r in enumerate(existing):
    if i < 10:                      # no owner on the listing: the stored owner must survive
        for k in OWNER_FIELDS:
            r[k] = ""
    elif i < 20:                    # owner name written differently
        original = r["owner_name"]
        r["owner_name"] = variant(original)
        variants.append({"apn": r["apn"], "stored_name": original, "listing_name": r["owner_name"]})

def new_parcel(n, owner, mail, phone, ptype=None):
    return {"apn": f"TEST-P23-{n:03d}", "street": f"{100 + n} Test Quarry Way", "city": "Davis", "state": "CA",
            "zip": "95616", "property_type": ptype or ["Office", "Retail", "Industrial"][n % 3],
            "building_sf": str(4000 + 250 * n), "year_built": str(1970 + n), "owner_name": owner,
            "owner_mail_street": mail, "owner_mail_city": "Davis" if mail else "",
            "owner_mail_state": "CA" if mail else "", "owner_mail_zip": "95616" if mail else "", "owner_phone": phone}

# (kind, expected confidence, owner A, owner B, same phone)
PAIRS = [
    ("person_company_phone", 0.95, "Test Basalt Holdings LLC", "Dana Pairwell", True),
    ("person_company_phone", 0.95, "Test Cobalt Properties LLC", "Miguel Pairwell", True),
    ("person_company_phone", 0.95, "Test Flint Ventures LLC", "Anita Pairwell", True),
    ("person_company_address", 0.6, "Test Garnet Holdings LLC", "Colin Streetly", False),
    ("person_company_address", 0.6, "Test Jasper Realty Inc", "Mei Streetly", False),
    ("person_company_address", 0.6, "Test Marble Partners LP", "Jonas Streetly", False),
    ("company_company_phone", 0.8, "Test Onyx Holdings LLC", "Test Opal Investments Inc", True),
    ("company_company_phone", 0.8, "Test Pumice Properties LLC", "Test Quartz Realty Inc", True),
    ("company_company_phone", 0.8, "Test Shale Ventures LLC", "Test Slate Partners LP", True),
    ("company_company_phone", 0.8, "Test Topaz Holdings LLC", "Test Tuff Properties LLC", True),
]
pair_rows, planted, n = [], [], 0
for p, (kind, conf, a, b, same_phone) in enumerate(PAIRS, 1):
    mail = f"{p}00 Test Mailbox Row"
    for j, owner in enumerate((a, b)):
        n += 1
        phone = f"(916) 555-{200 + p:04d}" if same_phone else f"(916) 555-{300 + 10 * p + j:04d}"
        pair_rows.append(new_parcel(n, owner, mail, phone))
    planted.append({"pair": p, "kind": kind, "confidence": conf, "owner_a": a, "owner_b": b,
                    "apn_a": pair_rows[-2]["apn"], "apn_b": pair_rows[-1]["apn"],
                    "source": "listings" if p <= 5 else "broker_sheet"})

plain = [new_parcel(21 + i, f"Test Plain {w} LLC", f"{i + 1} Test Solo Ct", f"(916) 555-{400 + i:04d}")
         for i, w in enumerate(["Amber", "Beryl", "Coral", "Jade"])]
bad = new_parcel(25, "Test Bad Picklist LLC", "9 Test Solo Ct", "(916) 555-0409", ptype="Castle")

listings = pair_rows[:10] + existing
sheet = pair_rows[10:] + plain + [bad]
tenants = random.sample(range(10, 40), 10) + [0, 2]        # 10 existing + 2 new parcels in the feed
ends = ["2027-08-15", "2027-01-15", "2027-02-28", "2027-03-31", "2027-05-31", "2027-07-31", "2027-09-30", "2027-11-30",
        "2028-06-30", "2029-01-31", "2030-12-31", "2027-04-30", "2028-10-31"]
for r in listings + sheet:
    r.update(tenant_name="", lease_end="", test_label=LABEL)
for i, row in enumerate([listings[t] for t in tenants] + [sheet[10]]):
    row.update(tenant_name=f"TEST P23 Tenant {i + 1:02d}", lease_end=ends[i])

json.dump({"rows": listings}, open(OUT / "listings.json", "w"), indent=1)
with open(OUT / "broker_sheet.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=FIELDS + LEASE + ["test_label"])
    w.writeheader()
    w.writerows(sheet)
json.dump({"pairs": planted, "name_variants": variants}, open(OUT / "expected_matches.json", "w"), indent=1)

CALLS = [
    ("Interested", "2026-12-04", "send the rent roll", "Owner said they want to sell next spring and asked me to send the rent roll. I said I would send it and call again on December 4, 2026."),
    ("Not_Interested", "", "", "Owner said no, they plan to keep the building for the family and asked us not to follow up on a sale. We ended the call there."),
    ("Call_Back", "2026-12-08", "call back", "They were walking into a meeting and asked me to call back on December 8, 2026 in the morning."),
    ("No_Answer", "", "", "Rang twice, nobody picked up and the voicemail box was full."),
    ("Interested", "2026-12-11", "tour", "Owner is open to a lease listing. We agreed on a building tour on December 11, 2026 at ten."),
    ("Call_Back", "2027-01-05", "call", "Owner said the partners meet after the holidays. Call again on January 5, 2027."),
    ("Interested", "", "email comparable sales", "Owner liked the idea of a valuation and asked me to email comparable sales. No date was agreed."),
    ("Not_Interested", "", "", "The property was refinanced last month and the owner is not selling or leasing. They were clear about it."),
    ("Call_Back", "2026-12-15", "speak with the accountant", "Owner wants to speak with the accountant first and asked for a call on December 15, 2026."),
    ("No_Answer", "2026-12-02", "try again", "No answer. I left a short voicemail and will try again on December 2, 2026."),
]
callers = [r for r in county if r["owner_name"] and r["apn"] not in seen][:len(CALLS)]
json.dump([{"id": f"T{i + 1:02d}", "apn": r["apn"], "contact_name": f"TEST P23 Contact {i + 1:02d}", "transcript": text,
            "expected": {"outcome": o, "next_step_date": d, "next_step_contains": s}}
           for i, (r, (o, d, s, text)) in enumerate(zip(callers, CALLS))],
          open(OUT / "call_transcripts.json", "w"), indent=1)

assert len(listings) == 40 and len(sheet) == 15 and len({r["apn"] for r in listings + sheet}) == 55
print("listings", len(listings), "sheet", len(sheet), "pairs", len(planted),
      "tenants", sum(bool(r["tenant_name"]) for r in listings), "+", sum(bool(r["tenant_name"]) for r in sheet),
      "no-owner", sum(not r["owner_name"] for r in listings), "variants", len(variants))
