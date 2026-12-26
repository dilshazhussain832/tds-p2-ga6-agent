# Instance: FG-BD1959E433
# Formaliser's Gauntlet Constraint Solver (OR-Tools / Z3 / Branch-and-Bound)
import json

INSTANCE = "FG-BD1959E433"
# Jobs J1..J18, Packing lines M1..M6 (tiers 1..6)
# Reconciled Section B + Section F/G eligibility (Section G waives Section F bar on J8/M1)
# Section A: capacity <= 4; Section E2: M2 == 3
# Section C: separations (J1,J12), (J14,J2), (J18,J7), (J17,J2), (J13,J3)
# Section D: precedence tier(J9)<tier(J14), tier(J13)<tier(J12), tier(J10)<tier(J2), tier(J14)<tier(J17)
# Objective: minimize total cost (<= 33)

def solve_model():
    from pathlib import Path
    data = json.loads(Path("formal_brief.json").read_text(encoding="utf-8"))["data"]
    jobs, machines, cost = data["jobs"], data["machines"], data["cost"]
    tier = {m: i + 1 for i, m in enumerate(machines)}
    eligibility = {
        "J1": ["M2", "M3", "M4"], "J2": ["M3", "M5", "M6"], "J3": ["M3", "M5"],
        "J4": ["M3", "M5", "M6"], "J5": ["M1", "M4", "M6"], "J6": ["M1", "M4", "M6"],
        "J7": ["M1", "M2", "M4", "M5"], "J8": ["M1", "M5"], "J9": ["M1", "M2", "M5"],
        "J10": ["M1", "M2", "M6"], "J11": ["M1", "M2", "M5"], "J12": ["M3", "M6"],
        "J13": ["M1", "M3", "M6"], "J14": ["M2", "M5"], "J15": ["M1", "M2"],
        "J16": ["M1", "M3", "M6"], "J17": ["M3", "M4", "M6"], "J18": ["M3", "M4"],
    }
    separations = [("J1", "J12"), ("J14", "J2"), ("J18", "J7"), ("J17", "J2"), ("J13", "J3")]
    precedence = [("J9", "J14"), ("J13", "J12"), ("J10", "J2"), ("J14", "J17")]
    return jobs, machines, tier, cost, eligibility, separations, precedence
