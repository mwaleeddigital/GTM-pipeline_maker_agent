"""Writes the sample files for the people side of the demo (leads, champions, replies, CRM history).

The market side of the demo (companies, jobs, news, signals) is real public data. Everything here is about
people and deals, so it is fictional: invented names on the reserved .example domain. Seeded, so it never changes.
"""

import csv
import random
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data" / "fixtures"
OUT.mkdir(parents=True, exist_ok=True)
rng = random.Random(7)

FIRST = ["Avery", "Jordan", "Riley", "Morgan", "Casey", "Taylor", "Quinn", "Reese", "Harper", "Rowan", "Elliot",
         "Sasha", "Devon", "Kendall", "Parker", "Drew", "Hayden", "Emerson", "Blake", "Cameron", "Logan", "Skyler"]
LAST = ["Nguyen", "Patel", "Garcia", "Kim", "Okafor", "Silva", "Cohen", "Rossi", "Haddad", "Novak", "Ibrahim",
        "Larsen", "Mendes", "Akhtar", "Brennan", "Duarte", "Fischer", "Kowalski", "Tanaka", "Vance"]
COS = ["Northwind Lending", "Bluepeak Payments", "Harborline Bank", "Cedar Card Co", "Lumen Credit", "Tidewater Pay",
       "Granite Ledger", "Brightpath Finance", "Meridian Money", "Summit Treasury", "Orchard Capital Tech",
       "Keystone Remit", "Riverbend Wallet", "Atlas Underwriting", "Copperleaf BaaS"]
TITLES = ["Head of Compliance", "VP Risk", "BSA Officer", "Compliance Analyst", "Director of Operations",
          "Fraud Operations Lead", "Chief Compliance Officer", "Software Engineer", "Marketing Manager",
          "VP Operations", "AML Investigations Manager", "Product Manager"]


def dom(co):
    return co.lower().replace(" ", "") + ".example"


# ---- inbound leads: messy headers, casing, duplicates, bad emails
rows = []
people = []
for i in range(46):
    f, l, co = rng.choice(FIRST), rng.choice(LAST), rng.choice(COS)
    people.append((f, l, co))
    email = f"{f}.{l}@{dom(co)}".lower()
    rows.append({"Full Name": f"{f} {l}", "E-mail": email, "Job Title": rng.choice(TITLES), "Company Name": co,
                 "Website": f"https://www.{dom(co)}", "Lead Source": rng.choice(["webinar", "demo request", "ebook", "event"])})
# duplicates: same person with a different email or messy casing
for f, l, co in rng.sample(people, 6):
    rows.append({"Full Name": f"{f.upper()} {l.lower()}", "E-mail": f"{f[0]}{l}@{dom(co)}".lower(), "Job Title": "",
                 "Company Name": co + ", Inc.", "Website": dom(co), "Lead Source": "event"})
for f, l, co in rng.sample(people, 3):
    rows.append({"Full Name": f"  {f} {l} ", "E-mail": f" {f}.{l}@{dom(co)} ".upper(), "Job Title": rng.choice(TITLES),
                 "Company Name": co, "Website": "", "Lead Source": "webinar"})
rows += [
    {"Full Name": "Info Desk", "E-mail": f"info@{dom(COS[0])}", "Job Title": "", "Company Name": COS[0], "Website": "", "Lead Source": "ebook"},
    {"Full Name": "Pat Lee", "E-mail": "pat.lee@gmail.com", "Job Title": "Consultant", "Company Name": "", "Website": "", "Lead Source": "ebook"},
    {"Full Name": "Test User", "E-mail": "test@mailinator.com", "Job Title": "", "Company Name": "Test", "Website": "", "Lead Source": "ebook"},
    {"Full Name": "Robin Hart", "E-mail": "robin.hart@@" + dom(COS[3]), "Job Title": "VP Risk", "Company Name": COS[3], "Website": "", "Lead Source": "event"},
    {"Full Name": "No Email", "E-mail": "", "Job Title": "CFO", "Company Name": COS[5], "Website": "", "Lead Source": "event"},
]
rng.shuffle(rows)
with (OUT / "inbound_leads.csv").open("w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0]))
    w.writeheader(); w.writerows(rows)

# ---- champions and a later enrichment refresh
champs, refresh = [], []
for i in range(14):
    f, l = FIRST[i], LAST[i]
    co = COS[i % len(COS)]
    e = f"{f}.{l}@{dom(co)}".lower()
    champs.append({"name": f"{f} {l}", "email": e, "title": rng.choice(TITLES[:7]), "company": co})
    if i in (1, 4, 8, 11):
        new = COS[(i + 5) % len(COS)]
        refresh.append({"email": e, "current_company": new, "current_domain": dom(new),
                        "current_title": rng.choice(["Head of Compliance", "VP Risk", "Chief Compliance Officer"]),
                        "source": "enrichment refresh"})
    else:
        refresh.append({"email": e, "current_company": co, "current_domain": dom(co), "current_title": champs[-1]["title"],
                        "source": "enrichment refresh"})
for name, data in (("champions.csv", champs), ("champion_refresh.csv", refresh)):
    with (OUT / name).open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(data[0])); w.writeheader(); w.writerows(data)

# ---- replies
replies = [
    "Thanks for reaching out. This is timely, we're reworking our AML alert process. Can you send some times next week?",
    "Not a priority this quarter, we're mid-migration. Try me again next year.",
    "I'm out of the office until December 8 with limited access to email.",
    "Please remove me from your list.",
    "We already use an in-house tool for this, built it last year.",
    "I'm not the right person. Please reach out to Dana Whitfield, our BSA Officer.",
    "Sounds interesting. Happy to chat, what does pricing look like for a team of 12 analysts?",
    "No thanks.",
    "Who else in fintech uses this? Send over a case study and I'll take a look.",
    "Looping in our VP Risk who owns this. Let's set up a call.",
    "On parental leave, back on January 15.",
    "Interesting timing, our partner bank just asked for a full KYB evidence refresh. Let's talk.",
]
with (OUT / "replies.csv").open("w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=["lead_email", "body"]); w.writeheader()
    for i, b in enumerate(replies):
        f, l, co = people[i]
        w.writerow({"lead_email": f"{f}.{l}@{dom(co)}".lower(), "body": b})

# ---- CRM history: deals from signal-sourced and list-sourced outreach (dates relative to today)
deals = []
STAGES = ["prospecting", "discovery", "evaluation", "proposal", "negotiation", "closed_won", "closed_lost"]
owners = ["Jordan Blake", "Priya Shah", "Marcus Lee", "Ana Torres", "Sam Okafor"]
NAMES = [f"{a} {b}" for a in ['Apex', 'Beacon', 'Crest', 'Delta', 'Ember', 'Fable', 'Glade', 'Helix', 'Iron', 'Juniper',
                                'Kite', 'Lark'] for b in ['Pay', 'Lend', 'Bank', 'Card', 'Credit', 'Ledger', 'Wallet', 'Capital']]
rng.shuffle(NAMES)
for i in range(90):
    src = "signal" if i % 2 == 0 else "list"
    co = NAMES[i]
    met = rng.random() < (0.34 if src == "signal" else 0.17)
    if not met:
        stage = "prospecting"
    else:
        r = rng.random()
        stage = rng.choice(["discovery", "evaluation"]) if r < 0.35 else rng.choice(["proposal", "negotiation"]) if r < 0.6 \
            else ("closed_won" if rng.random() < (0.55 if src == "signal" else 0.4) else "closed_lost")
    amount = rng.choice([24000, 36000, 48000, 60000, 72000, 96000]) if stage in ("proposal", "negotiation", "closed_won", "closed_lost") else \
        (rng.choice([0, 36000]) if stage in ("discovery", "evaluation") else 0)
    created = rng.randint(10, 160)
    r2 = rng.random()
    idle = 0 if stage.startswith("closed") else min(created, rng.randint(0, 14) if r2 < 0.7 else
                                                     rng.randint(15, 40) if r2 < 0.9 else rng.randint(41, 90))
    deals.append({"company": co, "domain": co.lower().replace(" ", "") + ".example", "source": src, "stage": stage,
                  "amount": amount, "owner": rng.choice(owners) if rng.random() > 0.04 else "",
                  "created_days_ago": created, "idle_days": idle, "won": int(stage == "closed_won") if stage.startswith("closed") else ""})
# two deliberate duplicates
deals.append({**deals[3], "stage": "discovery", "created_days_ago": 12, "idle_days": 3, "won": ""})
deals.append({**deals[10], "stage": "evaluation", "created_days_ago": 30, "idle_days": 25, "won": ""})
with (OUT / "crm_deals.csv").open("w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(deals[0])); w.writeheader(); w.writerows(deals)
print("fixtures written:", sorted(p.name for p in OUT.iterdir()))
