"""Standardized Prescription Intelligence v2 status projection.

This layer does not re-extract or prescribe. It projects stored prescription
items into explicit safety stages for UI/agent orchestration.
"""
from __future__ import annotations

from typing import Any

from .prescription_service import get_prescription


EXTRACTED = "EXTRACTED"
LOW_CONFIDENCE = "LOW_CONFIDENCE"
AMBIGUOUS = "AMBIGUOUS"
REVIEW_REQUIRED = "REVIEW_REQUIRED"
MATCHED = "MATCHED"
VERIFIED = "VERIFIED"
FULFILMENT_READY = "FULFILMENT_READY"


AUTONOMOUS_PRESCRIBING_MUST_REMAIN_DISABLED = True

KNOWN_DRUG_INTERACTIONS = [
    {
        "pair": ("warfarin", "aspirin"),
        "severity": "CRITICAL",
        "title": "Severe Bleeding Risk",
        "description": "Concurrent anticoagulant (Warfarin) and antiplatelet (Aspirin) therapy substantially increases major hemorrhage risk.",
    },
    {
        "pair": ("warfarin", "ibuprofen"),
        "severity": "CRITICAL",
        "title": "Severe Gastrointestinal Bleeding Risk",
        "description": "NSAIDs damage GI mucosa and impair platelet aggregation while Warfarin prevents coagulation.",
    },
    {
        "pair": ("ramipril", "spironolactone"),
        "severity": "HIGH",
        "title": "Hyperkalemia Risk",
        "description": "Co-administration of ACE inhibitors and potassium-sparing diuretics may induce life-threatening hyperkalemia.",
    },
    {
        "pair": ("telmisartan", "spironolactone"),
        "severity": "HIGH",
        "title": "Hyperkalemia Risk",
        "description": "Co-administration of ARBs and potassium-sparing diuretics may induce life-threatening hyperkalemia.",
    },
    {
        "pair": ("atorvastatin", "clarithromycin"),
        "severity": "HIGH",
        "title": "Rhabdomyolysis Risk",
        "description": "Clarithromycin strongly inhibits CYP3A4, elevating statin concentrations and risking severe myopathy/rhabdomyolysis.",
    },
    {
        "pair": ("simvastatin", "clarithromycin"),
        "severity": "HIGH",
        "title": "Rhabdomyolysis Risk",
        "description": "Clarithromycin elevates Simvastatin levels dramatically. Combination is strongly contraindicated.",
    },
    {
        "pair": ("sildenafil", "nitroglycerin"),
        "severity": "CRITICAL",
        "title": "Profound Hypotension Risk",
        "description": "PDE5 inhibitors potentiate the hypotensive effect of nitrates, risking cardiovascular collapse.",
    },
    {
        "pair": ("fluoxetine", "tramadol"),
        "severity": "HIGH",
        "title": "Serotonin Syndrome Risk",
        "description": "Co-prescribing serotonergic agents elevates central serotonin levels with risk of serotonin syndrome.",
    },
    {
        "pair": ("metformin", "contrast"),
        "severity": "HIGH",
        "title": "Lactic Acidosis Risk",
        "description": "Iodinated contrast can cause acute kidney injury, causing Metformin accumulation and lactic acidosis.",
    },
]

KNOWN_ALLERGY_FAMILIES = {
    "penicillin": ["amoxicillin", "ampicillin", "penicillin", "augmentin", "piperacillin", "clavulanate"],
    "sulfa": ["sulfamethoxazole", "cotrimoxazole", "bactrim", "sulfasalazine"],
    "nsaid": ["aspirin", "ibuprofen", "naproxen", "diclofenac", "ketorolac", "celecoxib", "indomethacin"],
}

KNOWN_CONDITION_CONTRAINDICATIONS = {
    "asthma": {
        "drugs": ["propranolol", "atenolol", "metoprolol", "carvedilol", "aspirin", "ibuprofen"],
        "reason": "Non-selective beta-blockers trigger severe bronchospasm; NSAIDs can trigger aspirin-exacerbated respiratory disease.",
    },
    "chronic_kidney_disease": {
        "drugs": ["ibuprofen", "diclofenac", "naproxen", "ketorolac"],
        "reason": "NSAIDs inhibit renal prostaglandins, precipitating acute kidney injury and fluid retention.",
    },
    "peptic_ulcer": {
        "drugs": ["aspirin", "ibuprofen", "diclofenac", "naproxen"],
        "reason": "NSAIDs disrupt gastric mucosal defenses, carrying high risk of GI ulceration and bleeding.",
    },
    "hypertension": {
        "drugs": ["pseudoephedrine", "phenylephrine"],
        "reason": "Sympathomimetic decongestants cause systemic vasoconstriction and acute blood pressure spikes.",
    },
}

KNOWN_DUPLICATE_THERAPY_CLASSES = {
    "nsaid": ["ibuprofen", "naproxen", "diclofenac", "aceclofenac", "indomethacin", "combiflam"],
    "ppi": ["omeprazole", "pantoprazole", "rabeprazole", "esomeprazole", "lansoprazole"],
    "ace_inhibitor": ["enalapril", "ramipril", "lisinopril", "captopril", "perindopril"],
    "arb": ["losartan", "telmisartan", "valsartan", "olmesartan", "candesartan"],
    "paracetamol": ["paracetamol", "acetaminophen", "crocin", "calpol", "dolo", "combiflam"],
}


def _clean_med(name: str | None) -> str:
    if not name:
        return ""
    import re
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def check_medication_safety(
    items: list[dict],
    patient_allergies: list[str] | None = None,
    patient_conditions: list[str] | None = None,
) -> dict[str, Any]:
    """
    Evaluates duplicate therapies, drug-drug interactions, allergy alerts, and condition contraindications.
    Strictly non-prescribing clinical decision support.
    """
    cleaned_meds = []
    for it in items:
        raw_name = str(it.get("medicine_name") or it.get("name") or "").strip()
        if raw_name:
            cleaned_meds.append({"raw": raw_name, "clean": _clean_med(raw_name), "item": it})

    alerts = []
    duplicate_therapies = []
    interactions = []
    allergy_alerts = []
    condition_alerts = []

    # 1. Duplicate therapy detection
    for class_name, drugs in KNOWN_DUPLICATE_THERAPY_CLASSES.items():
        matched = []
        for m in cleaned_meds:
            if any(d in m["clean"] for d in drugs):
                matched.append(m["raw"])
        if len(matched) > 1:
            alert = {
                "alert_type": "DUPLICATE_THERAPY",
                "class_name": class_name,
                "medications": matched,
                "severity": "MODERATE",
                "description": f"Multiple medications detected belonging to the same therapeutic class ({class_name}): {', '.join(matched)}. Verify intentional combination.",
            }
            duplicate_therapies.append(alert)
            alerts.append(alert)

    # 2. Drug-Drug Interactions
    for i in range(len(cleaned_meds)):
        for j in range(i + 1, len(cleaned_meds)):
            m1 = cleaned_meds[i]
            m2 = cleaned_meds[j]
            for ddi in KNOWN_DRUG_INTERACTIONS:
                p1, p2 = ddi["pair"]
                if (p1 in m1["clean"] and p2 in m2["clean"]) or (p2 in m1["clean"] and p1 in m2["clean"]):
                    interaction = {
                        "alert_type": "DRUG_INTERACTION",
                        "pair": [m1["raw"], m2["raw"]],
                        "severity": ddi["severity"],
                        "title": ddi["title"],
                        "description": ddi["description"],
                    }
                    interactions.append(interaction)
                    alerts.append(interaction)

    # 3. Allergy Contraindications
    if patient_allergies:
        normalized_allergies = [str(a).strip().lower() for a in patient_allergies if a]
        for m in cleaned_meds:
            for allergy_family, drugs in KNOWN_ALLERGY_FAMILIES.items():
                if any(allergy_family in a for a in normalized_allergies):
                    if any(d in m["clean"] for d in drugs):
                        al_alert = {
                            "alert_type": "ALLERGY_CONTRAINDICATION",
                            "medication": m["raw"],
                            "allergy_family": allergy_family,
                            "severity": "CRITICAL",
                            "description": f"Patient has declared allergy to '{allergy_family}'. Medication '{m['raw']}' belongs to this class.",
                        }
                        allergy_alerts.append(al_alert)
                        alerts.append(al_alert)

    # 4. Condition Contraindications
    if patient_conditions:
        normalized_conds = [str(c).strip().lower() for c in patient_conditions if c]
        for m in cleaned_meds:
            for cond_key, cond_info in KNOWN_CONDITION_CONTRAINDICATIONS.items():
                if any(cond_key in c for c in normalized_conds):
                    if any(d in m["clean"] for d in cond_info["drugs"]):
                        cd_alert = {
                            "alert_type": "CONDITION_CONTRAINDICATION",
                            "medication": m["raw"],
                            "condition": cond_key,
                            "severity": "HIGH",
                            "description": f"Medication '{m['raw']}' carries known risk in patients with {cond_key.replace('_', ' ')}: {cond_info['reason']}",
                        }
                        condition_alerts.append(cd_alert)
                        alerts.append(cd_alert)

    return {
        "safe": len([a for a in alerts if a["severity"] in {"CRITICAL", "HIGH"}]) == 0,
        "critical_alerts_count": len([a for a in alerts if a["severity"] == "CRITICAL"]),
        "high_alerts_count": len([a for a in alerts if a["severity"] == "HIGH"]),
        "moderate_alerts_count": len([a for a in alerts if a["severity"] == "MODERATE"]),
        "duplicate_therapies": duplicate_therapies,
        "interactions": interactions,
        "allergy_alerts": allergy_alerts,
        "condition_alerts": condition_alerts,
        "all_alerts": alerts,
        "disclaimer": (
            "Clinical decision support only. ZENDOC does not autonomously prescribe or modify medications. "
            "All prescription decisions remain the sole legal and clinical responsibility of the licensed human physician."
        ),
    }


def reconcile_prescriptions(current_items: list[dict], existing_items: list[dict]) -> dict[str, Any]:
    """
    Performs medication reconciliation comparing a new prescription against historical active regimens.
    """
    curr_cleaned = {_clean_med(it.get("medicine_name") or it.get("name")): it for it in current_items if it.get("medicine_name") or it.get("name")}
    hist_cleaned = {_clean_med(it.get("medicine_name") or it.get("name")): it for it in existing_items if it.get("medicine_name") or it.get("name")}

    continued = []
    new_meds = []
    discontinued_or_prior = []

    for key, it in curr_cleaned.items():
        if key in hist_cleaned:
            continued.append({
                "medicine_name": it.get("medicine_name") or it.get("name"),
                "status": "CONTINUED",
                "current_dosage": it.get("dosage"),
                "prior_dosage": hist_cleaned[key].get("dosage"),
            })
        else:
            new_meds.append({
                "medicine_name": it.get("medicine_name") or it.get("name"),
                "status": "NEW_PRESCRIPTION",
                "dosage": it.get("dosage"),
            })

    for key, it in hist_cleaned.items():
        if key not in curr_cleaned:
            discontinued_or_prior.append({
                "medicine_name": it.get("medicine_name") or it.get("name"),
                "status": "NOT_IN_CURRENT_PRESCRIPTION",
                "prior_dosage": it.get("dosage"),
            })

    return {
        "status": "RECONCILED",
        "continued_medications": continued,
        "new_medications": new_meds,
        "unmentioned_prior_medications": discontinued_or_prior,
        "total_current": len(curr_cleaned),
        "total_prior": len(hist_cleaned),
    }


def prescription_intelligence_state(prescription_id: int, actor: Any = None) -> dict:
    prescription = get_prescription(int(prescription_id), actor=actor)
    raw_items = prescription.get("items", [])
    projected = [_project_item(item) for item in raw_items]

    if not projected:
        overall = REVIEW_REQUIRED
    elif any(item["stage"] in {LOW_CONFIDENCE, AMBIGUOUS, REVIEW_REQUIRED} for item in projected):
        overall = REVIEW_REQUIRED
    elif all(item["stage"] == FULFILMENT_READY for item in projected):
        overall = FULFILMENT_READY
    elif all(item["stage"] in {VERIFIED, FULFILMENT_READY} for item in projected):
        overall = VERIFIED
    else:
        overall = MATCHED

    # Run medication safety check
    safety_analysis = check_medication_safety(raw_items)

    return {
        "prescription_id": prescription["id"],
        "overall_stage": overall,
        "needs_review": overall == REVIEW_REQUIRED,
        "fulfilment_ready": overall == FULFILMENT_READY,
        "items": projected,
        "safety": {
            "autonomous_prescribing": False,
            "automatic_substitution": False,
            "automatic_dose_change": False,
            "automatic_frequency_change": False,
            "automatic_form_change": False,
            "automatic_order_submission": False,
        },
        "safety_analysis": safety_analysis,
    }


def _project_item(item: dict) -> dict:
    confidence = _confidence(item.get("extraction_confidence"))
    review = str(item.get("review_status") or "").strip().lower()
    sku_id = item.get("sku_id")
    medicine_name = str(item.get("medicine_name") or "").strip()

    if not medicine_name:
        stage = AMBIGUOUS
        reason = "Medicine name is empty/ambiguous."
    elif confidence < 0.75:
        stage = LOW_CONFIDENCE
        reason = "Extraction confidence is below the safe review threshold."
    elif review == "item_review_required":
        stage = REVIEW_REQUIRED
        reason = "Stored extraction requires explicit human review."
    elif not sku_id:
        stage = AMBIGUOUS
        reason = "No exact medication SKU is attached; automatic fulfilment is blocked."
    elif review in {"verified", "user_confirmed"}:
        stage = FULFILMENT_READY
        reason = "Exact SKU is attached and review state allows fulfilment staging."
    else:
        stage = MATCHED
        reason = "Exact catalog match exists but final review state is not fulfilment-ready."

    return {
        "item_id": item.get("id"),
        "medicine_name": medicine_name,
        "strength_or_dosage": item.get("dosage"),
        "form": item.get("form"),
        "frequency": item.get("frequency"),
        "extraction_confidence": confidence,
        "review_status": review or None,
        "sku_id": sku_id,
        "stage": stage,
        "reason": reason,
    }


def _confidence(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(number, 1.0))


# ---------------------------------------------------------------------------
# Jan Aushadhi / PMBJP Generic Alternative Prompts
# ---------------------------------------------------------------------------

# Deterministic branded-to-generic mapping for high-volume Indian medicines.
# Source: PMBJP Product List (public data, janaushadhi.gov.in), WHO-GMP certified.
# Keys are lowercased canonical names / common brand substrings.
# Values: list of generic name + INN + available generic form notes.
# This table is a reference aide only — NOT a clinical substitution decision.
# Any switch requires a licensed pharmacist/physician evaluation.
#
# Update procedure: re-derive from the official PMBJP MRP list (CSV download at
# https://www.janaushadhi.gov.in/productportfolio/ProductmrpList).
_BRANDED_TO_GENERIC: dict[str, dict] = {
    # Analgesics / Antipyretics
    "paracetamol": {"generic": "Paracetamol IP", "pmbjp_available": True, "inn": "paracetamol"},
    "crocin": {"generic": "Paracetamol IP 500 mg", "pmbjp_available": True, "inn": "paracetamol"},
    "calpol": {"generic": "Paracetamol IP 500 mg", "pmbjp_available": True, "inn": "paracetamol"},
    "dolo": {"generic": "Paracetamol IP 650 mg", "pmbjp_available": True, "inn": "paracetamol"},
    "ibuprofen": {"generic": "Ibuprofen IP", "pmbjp_available": True, "inn": "ibuprofen"},
    "brufen": {"generic": "Ibuprofen IP 400 mg", "pmbjp_available": True, "inn": "ibuprofen"},
    "combiflam": {"generic": "Ibuprofen 400 mg + Paracetamol 325 mg", "pmbjp_available": True, "inn": "ibuprofen+paracetamol"},
    "diclofenac": {"generic": "Diclofenac Sodium IP", "pmbjp_available": True, "inn": "diclofenac"},
    "voveran": {"generic": "Diclofenac Sodium IP 50 mg", "pmbjp_available": True, "inn": "diclofenac"},
    # Antibiotics
    "amoxicillin": {"generic": "Amoxicillin IP", "pmbjp_available": True, "inn": "amoxicillin"},
    "mox": {"generic": "Amoxicillin IP 500 mg", "pmbjp_available": True, "inn": "amoxicillin"},
    "azithromycin": {"generic": "Azithromycin IP", "pmbjp_available": True, "inn": "azithromycin"},
    "azithral": {"generic": "Azithromycin IP 500 mg", "pmbjp_available": True, "inn": "azithromycin"},
    "zithromax": {"generic": "Azithromycin IP 500 mg", "pmbjp_available": True, "inn": "azithromycin"},
    "ciprofloxacin": {"generic": "Ciprofloxacin IP", "pmbjp_available": True, "inn": "ciprofloxacin"},
    "ciplox": {"generic": "Ciprofloxacin IP 500 mg", "pmbjp_available": True, "inn": "ciprofloxacin"},
    "levofloxacin": {"generic": "Levofloxacin IP", "pmbjp_available": True, "inn": "levofloxacin"},
    "levaquin": {"generic": "Levofloxacin IP 500 mg", "pmbjp_available": True, "inn": "levofloxacin"},
    "metronidazole": {"generic": "Metronidazole IP", "pmbjp_available": True, "inn": "metronidazole"},
    "flagyl": {"generic": "Metronidazole IP 400 mg", "pmbjp_available": True, "inn": "metronidazole"},
    # Antihypertensives
    "amlodipine": {"generic": "Amlodipine Besilate IP", "pmbjp_available": True, "inn": "amlodipine"},
    "stamlo": {"generic": "Amlodipine Besilate IP 5 mg", "pmbjp_available": True, "inn": "amlodipine"},
    "telmisartan": {"generic": "Telmisartan IP", "pmbjp_available": True, "inn": "telmisartan"},
    "telma": {"generic": "Telmisartan IP 40 mg", "pmbjp_available": True, "inn": "telmisartan"},
    "atenolol": {"generic": "Atenolol IP", "pmbjp_available": True, "inn": "atenolol"},
    "tenormin": {"generic": "Atenolol IP 50 mg", "pmbjp_available": True, "inn": "atenolol"},
    "ramipril": {"generic": "Ramipril IP", "pmbjp_available": True, "inn": "ramipril"},
    "cardace": {"generic": "Ramipril IP 5 mg", "pmbjp_available": True, "inn": "ramipril"},
    # Statins
    "atorvastatin": {"generic": "Atorvastatin IP", "pmbjp_available": True, "inn": "atorvastatin"},
    "lipitor": {"generic": "Atorvastatin IP 10 mg", "pmbjp_available": True, "inn": "atorvastatin"},
    "storvas": {"generic": "Atorvastatin IP 10 mg", "pmbjp_available": True, "inn": "atorvastatin"},
    "rosuvastatin": {"generic": "Rosuvastatin IP", "pmbjp_available": True, "inn": "rosuvastatin"},
    "rozat": {"generic": "Rosuvastatin IP 10 mg", "pmbjp_available": True, "inn": "rosuvastatin"},
    # Antidiabetics
    "metformin": {"generic": "Metformin Hydrochloride IP", "pmbjp_available": True, "inn": "metformin"},
    "glycomet": {"generic": "Metformin Hydrochloride IP 500 mg", "pmbjp_available": True, "inn": "metformin"},
    "glimepiride": {"generic": "Glimepiride IP", "pmbjp_available": True, "inn": "glimepiride"},
    "amaryl": {"generic": "Glimepiride IP 2 mg", "pmbjp_available": True, "inn": "glimepiride"},
    # Antacids / GI
    "omeprazole": {"generic": "Omeprazole IP", "pmbjp_available": True, "inn": "omeprazole"},
    "omez": {"generic": "Omeprazole IP 20 mg", "pmbjp_available": True, "inn": "omeprazole"},
    "pantoprazole": {"generic": "Pantoprazole Sodium IP", "pmbjp_available": True, "inn": "pantoprazole"},
    "pan": {"generic": "Pantoprazole Sodium IP 40 mg", "pmbjp_available": True, "inn": "pantoprazole"},
    "ranitidine": {"generic": "Ranitidine Hydrochloride IP", "pmbjp_available": False, "inn": "ranitidine",
                   "notes": "Ranitidine withdrawn/restricted in many markets due to NDMA concerns. Consult physician."},
    # Antihistamines
    "cetirizine": {"generic": "Cetirizine Hydrochloride IP", "pmbjp_available": True, "inn": "cetirizine"},
    "cetzine": {"generic": "Cetirizine Hydrochloride IP 10 mg", "pmbjp_available": True, "inn": "cetirizine"},
    "levocetrizine": {"generic": "Levocetirizine Dihydrochloride IP", "pmbjp_available": True, "inn": "levocetirizine"},
    "montair": {"generic": "Montelukast 10 mg + Levocetirizine 5 mg", "pmbjp_available": True, "inn": "montelukast+levocetirizine"},
    # Vitamins / Supplements
    "vitamin d3": {"generic": "Cholecalciferol IP 60,000 IU", "pmbjp_available": True, "inn": "cholecalciferol"},
    "calcirol": {"generic": "Cholecalciferol IP 60,000 IU", "pmbjp_available": True, "inn": "cholecalciferol"},
    "calcium carbonate": {"generic": "Calcium Carbonate IP", "pmbjp_available": True, "inn": "calcium carbonate"},
    "shelcal": {"generic": "Calcium Carbonate + Vitamin D3", "pmbjp_available": True, "inn": "calcium carbonate+cholecalciferol"},
    # Respiratory
    "salbutamol": {"generic": "Salbutamol Sulphate IP", "pmbjp_available": True, "inn": "salbutamol"},
    "asthalin": {"generic": "Salbutamol Sulphate IP 100 mcg inhaler", "pmbjp_available": True, "inn": "salbutamol"},
    "budesonide": {"generic": "Budesonide IP", "pmbjp_available": True, "inn": "budesonide"},
    "budecort": {"generic": "Budesonide IP 200 mcg inhaler", "pmbjp_available": True, "inn": "budesonide"},
    "montelukast": {"generic": "Montelukast Sodium IP", "pmbjp_available": True, "inn": "montelukast"},
    "singulair": {"generic": "Montelukast Sodium IP 10 mg", "pmbjp_available": True, "inn": "montelukast"},
    # Thyroid
    "levothyroxine": {"generic": "Levothyroxine Sodium IP", "pmbjp_available": True, "inn": "levothyroxine"},
    "eltroxin": {"generic": "Levothyroxine Sodium IP 50 mcg", "pmbjp_available": True, "inn": "levothyroxine"},
    "thyronorm": {"generic": "Levothyroxine Sodium IP 50 mcg", "pmbjp_available": True, "inn": "levothyroxine"},
}


_PMBJP_DISCLAIMER = (
    "Generic alternatives are listed for patient awareness only. "
    "Any medication change requires evaluation and approval by your prescribing physician or a licensed pharmacist. "
    "ZENDOC does not autonomously substitute, recommend, or prescribe medicines. "
    "Stock availability at Jan Aushadhi Kendras is not guaranteed by ZENDOC."
)

_PMBJP_KENDRA_URL = "https://janaushadhi.gov.in/locate-kendra"
_PMBJP_PRODUCT_URL = "https://www.janaushadhi.gov.in/productportfolio/ProductmrpList"


def get_generic_alternatives(medicine_name: str) -> dict:
    """Return Jan Aushadhi / PMBJP generic alternative information for a branded medicine.

    This is a deterministic lookup against a curated reference table derived from
    the official PMBJP product MRP list. It does NOT fabricate prices, stock, or
    availability. Any result must be presented alongside the clinical disclaimer
    and must require physician/pharmacist evaluation before substitution.

    Args:
        medicine_name: Branded or INN name of the medicine to look up.

    Returns:
        dict with keys:
            - ``input_name``: the original query
            - ``match_found``: bool
            - ``generic_name``: canonical generic/INN name if found, else None
            - ``inn``: International Non-proprietary Name if found, else None
            - ``pmbjp_available``: whether PMBJP product list includes this generic (bool)
            - ``notes``: any safety/caveat notes from the reference table
            - ``source``: data provenance label
            - ``kendra_locator_url``: URL to find nearest Kendra
            - ``product_list_url``: URL to official PMBJP product/MRP list
            - ``disclaimer``: non-negotiable clinical disclaimer
    """
    import re
    cleaned = re.sub(r"[^a-z0-9 ]", "", str(medicine_name or "").lower()).strip()
    # Exact key match first, then substring match
    entry = _BRANDED_TO_GENERIC.get(cleaned)
    if entry is None:
        for key, val in _BRANDED_TO_GENERIC.items():
            if key in cleaned or cleaned in key:
                entry = val
                break
    if entry is None:
        return {
            "input_name": medicine_name,
            "match_found": False,
            "generic_name": None,
            "inn": None,
            "pmbjp_available": False,
            "notes": "No Jan Aushadhi reference entry found for this medicine name.",
            "source": "PMBJP_REFERENCE_TABLE_v2026_11",
            "kendra_locator_url": _PMBJP_KENDRA_URL,
            "product_list_url": _PMBJP_PRODUCT_URL,
            "disclaimer": _PMBJP_DISCLAIMER,
        }
    return {
        "input_name": medicine_name,
        "match_found": True,
        "generic_name": entry["generic"],
        "inn": entry.get("inn"),
        "pmbjp_available": entry.get("pmbjp_available", False),
        "notes": entry.get("notes", ""),
        "source": "PMBJP_REFERENCE_TABLE_v2026_11",
        "kendra_locator_url": _PMBJP_KENDRA_URL,
        "product_list_url": _PMBJP_PRODUCT_URL,
        "disclaimer": _PMBJP_DISCLAIMER,
    }


def get_prescription_generic_alternatives(prescription_id: int, actor: Any = None) -> dict:
    """Return Jan Aushadhi generic alternative prompts for all items in a prescription.

    Fetches the prescription via ``get_prescription`` (which enforces ownership),
    then looks up each item in the PMBJP reference table.

    Returns a dict with:
        - ``prescription_id``
        - ``alternatives``: list of per-item lookup results
        - ``pmbjp_matches``: count of items with a confirmed PMBJP generic
        - ``disclaimer``: non-negotiable clinical disclaimer
        - ``source``: data provenance
    """
    prescription = get_prescription(int(prescription_id), actor=actor)
    items = prescription.get("items", [])
    alternatives = []
    pmbjp_count = 0
    for item in items:
        name = str(item.get("medicine_name") or item.get("name") or "").strip()
        if not name:
            continue
        result = get_generic_alternatives(name)
        result["prescription_item_id"] = item.get("id")
        alternatives.append(result)
        if result["pmbjp_available"]:
            pmbjp_count += 1
    return {
        "prescription_id": prescription["id"],
        "alternatives": alternatives,
        "pmbjp_matches": pmbjp_count,
        "disclaimer": _PMBJP_DISCLAIMER,
        "source": "PMBJP_REFERENCE_TABLE_v2026_11",
    }
