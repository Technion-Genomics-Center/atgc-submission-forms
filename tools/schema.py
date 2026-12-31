# -*- coding: utf-8 -*-
"""Turn the surveyed workbooks into the per-application spec build.py renders.

This is where the decisions in docs/05_Analysis_Intake_Spec.md meet the raw
structure in the workbooks: retired options stripped, column names
canonicalised, typos fixed, the experimental-group column added. Everything it
changes is reported, because a silent rewrite of the lab's own wording is
exactly what this project exists to stop.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent))          # for atgc.retired

from data.applications import (EXTRACTION_COLUMNS, EXTRACTION_SERVICES,
                               FORM_PREPS, GROUP_OF, LABS,
                               NEEDS_CATALOG_ENTRY, READ_LENGTHS, published)
from survey_workbooks import survey, workbooks

from atgc.retired import retired_reason

# ── doc 05 §16.1 — canonical column names, and the spellings they replace ────
# "Quant. Method" says method; the answer is always an instrument, so the
# header now says so. One rename, applied everywhere, rather than three
# spellings of a vaguer word.
QUANT_COLUMN = "Quantified by"
QUANT_OPTIONS = ["Qubit", "Tapestation", "Nanodrop"]

CANONICAL_COLUMNS = {
    "quant. method": QUANT_COLUMN,
    "quant. method ": QUANT_COLUMN,
    "quant.method": QUANT_COLUMN,
    "ng/ul method": QUANT_COLUMN,
    "experimental group*": "Experimental group",
    "experiment group": "Experimental group",
    "# cells / tissue weight": "# cells / tissue weight [mg]",
    "remarks*": "Remarks",
    # Nitsan, 2026-08-13. Twelve workbooks said "Species", two said "Organism";
    # one word, and it is the one the lab uses.
    "species": "Organism",
}

# ── the module prompt's typo list, counted across the 20 workbooks ───────────
TYPOS = {
    "Basesapce": "BaseSpace",
    "basesapce": "BaseSpace",
    "insturment": "instrument",
    "Insturment": "Instrument",
    "numer": "number",
    "samle": "sample",
    "SpcaeRanger": "SpaceRanger",
    "coloumn": "column",
    # Nitsan, 2026-08-17. In the sc10X workbook, so it reached both the 10X form
    # and Illumina scRNA-seq, which borrows that layout.
    "caputred": "captured",
    "Caputred": "Captured",
}

# NOT fixed here: "RNA extraction [fibrouse tissue]" is a CATALOG SERVICE NAME,
# not a form label. Renaming it in the page would break the link to the catalog,
# the quote and the lab report — the exact drift this project exists to remove.
# It is a real typo, but it belongs to the reference data: fix it in Module 0
# and it flows through everywhere at once.
DATA_TYPOS_TO_REPORT = {
    "RNA extraction [fibrouse tissue]": "fibrouse -> fibrous (services.csv)",
}

# doc 05 §16.2/§16.3 — the two forms with no experimental-group column.
NO_EXPERIMENTAL_GROUP = {"cell-line-authentication", "dna-rna-quality-quantity"}

# Vocabularies that never reach the page: the instrument is gone (D5).
DROP_SETTING_COLUMNS = {"Miseq"}


def fix_typos(text):
    """Return (corrected, [(before, after), ...])."""
    if not text:
        return text, []
    out, changes = text, []
    for wrong, right in TYPOS.items():
        if wrong in out:
            out = out.replace(wrong, right)
            changes.append((wrong, right))
    return out, changes


def canonical_column(name):
    return CANONICAL_COLUMNS.get(name.strip().lower(), name.strip())


def catalog_flowcell_options():
    """Every flow cell we sell, from the catalog — not from the workbooks.

    The `Setting` sheets are years out of date: they list no P4 at all and miss
    P2 300M 600, while carrying MiSeq and P3 50 cycles that no longer exist. The
    catalog is the only current list, and "(seq only)" is what marks a
    sequencing-run line there.

    `label` is what the researcher picks; `catalog` is what gets exported, so a
    submission names the same service the quote does (D6).
    """
    import csv
    out = []
    path = ROOT.parent / "data" / "reference" / "services.csv"
    with open(path, encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            desc = row["description"]
            if "seq only" not in desc.lower() or row.get("active") != "1":
                continue
            out.append({
                "label": desc.replace(" (seq only)", ""),
                "catalog": desc,
                # doc: SE for the shortest read of each part, PE otherwise.
                "runmode": "Single read" if _flowcell_key(desc) in SE_DEFAULT
                           else "Paired end",
            })
    out.sort(key=lambda o: o["label"])
    return out


# Flow cells that default to single-read; everything else defaults to paired-end.
SE_DEFAULT = {("P1", "100"), ("P2", "100"), ("P3", "100"), ("P4", "50")}


def _catalog_flowcells():
    """The flow cells the facility actually offers, as {(part, cycles)}.

    The CATALOG is the authority here, not a regex. retired.py's non-XLEAP rule
    cannot judge these terms: the forms spell a flow cell "NextSeq 2000 P2 100
    cycles" while the catalog spells it "NextSeq 2000 P2 XLEAP 100 cycles (seq
    only)", so the rule wrongly retires the whole RunType vocabulary — and it
    wrongly KEEPS "P3 50 cycles", because that short form contains no "NextSeq"
    token to match on. Comparing against the active catalog entries gets both
    right: P4 50 cycles is offered, P3 50 cycles is not.
    """
    import csv
    offered = set()
    path = ROOT.parent / "data" / "reference" / "services.csv"
    with open(path, encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            if row["category"] != "Nextseq" or row.get("active") != "1":
                continue
            key = _flowcell_key(row["description"])
            if key:
                offered.add(key)
    return offered


_FC = re.compile(r"\bP([1-4])\b.*?(\d+)\s*cycles", re.I | re.S)


def _flowcell_key(text):
    """('P2', '100') for any spelling of a NextSeq flow cell, else None."""
    m = _FC.search(text or "")
    return (f"P{m.group(1)}".upper(), m.group(2)) if m else None


OFFERED_FLOWCELLS = None


def clean_vocabulary(values):
    """Drop retired terms. Returns (kept, [(term, reason), ...])."""
    global OFFERED_FLOWCELLS
    if OFFERED_FLOWCELLS is None:
        OFFERED_FLOWCELLS = _catalog_flowcells()

    kept, dropped = [], []
    for v in values:
        # MiSeq and other withdrawn product lines: retired.py is right.
        reason = retired_reason(v)
        if reason and "miseq" in v.lower().replace(" ", ""):
            dropped.append((v, reason))
            continue

        key = _flowcell_key(v)
        if key:
            if key in OFFERED_FLOWCELLS:
                kept.append(v)
            else:
                dropped.append((v, f"{key[0]} {key[1]} cycles is not an active "
                                   f"catalog flow cell"))
            continue

        if reason:
            dropped.append((v, reason))
        else:
            kept.append(v)
    return kept, dropped


def routing_for(slug):
    """Who this application's completed form is emailed to, per lab.

    Read from data/routing.csv so Nitsan can edit recipients in Excel without
    touching code — the same pattern the rest of the platform uses for
    reference data.

    A BLANK `to` means the application is NOT offered at that lab, so the row is
    dropped and the lab never appears in the dropdown. scRNA-seq, Spatial, CLA,
    Olink and RRBS run at Medicine only, and offering Emerson would send those
    samples to a building that cannot process them.

    Falls back to LABS only if the application has no rows at all, so a newly
    added form still has somewhere to go rather than silently having no
    recipient.
    """
    import csv
    path = ROOT / "data" / "routing.csv"
    rows = []
    if path.exists():
        with open(path, encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                if r["application_slug"] != slug:
                    continue
                split = lambda v: [x.strip() for x in (v or "").replace(",", ";").split(";") if x.strip()]
                to = split(r["to"])
                if not to:            # blank = not offered at this lab
                    continue
                rows.append({"lab": r["lab"], "to": to, "cc": split(r["cc"])})
    if not rows:
        rows = [{"lab": l["label"], "to": l["to"], "cc": []} for l in LABS]
    return rows


def _prep_aliases():
    """Nitsan's confirmed form-term -> catalog-name mappings.

    The workbooks name a prep loosely ("Exome", "16S"); a quote names the
    service exactly ("Twist Exome library prep"). Matching is what lets a
    researcher pick the right prep straight off their quote, so the mapping is
    a data file rather than code — rows marked CHECK are proposals awaiting
    confirmation and are IGNORED until the confidence says otherwise.
    """
    import csv
    path = ROOT / "data" / "prep_aliases.csv"
    out = {}
    if not path.exists():
        return out
    with open(path, encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            canon = (r.get("catalog_name") or "").strip()
            conf = (r.get("confidence") or "").strip().lower()
            if canon and conf not in ("check", "keep", ""):
                out[_squash(r["form_term"])] = canon
    return out


PREP_ALIASES = None


# Nitsan, 2026-08-12: the catalog splits single-cell and spatial services by
# PROJECT SIZE for pricing — [2 samples], [3 samples], [2 slides] — but the base
# service is one thing. The researcher picks the service; staff pick the size
# when quoting, from the sample count.
#
# Size is not the only thing in those brackets, though. "[1BC, 2 samples]" and
# "[4BC, 4 samples]" differ by barcode count as well, and THAT is a real choice
# the researcher makes. So drop only the size component and keep the rest:
#     [1BC, 2 samples]     -> [1BC]
#     [4 samples project]  -> (gone)
#     [2 slides]           -> (gone)
_SIZE_PART = re.compile(r"^\s*\d+\s*(sample|slide|plate)s?\b.*$", re.I)


def base_service(description):
    """A priced variant reduced to the service behind it."""
    def trim(match):
        parts = [p.strip() for p in match.group(1).split(",")]
        kept = [p for p in parts if p and not _SIZE_PART.match(p)]
        return (" [" + ", ".join(kept) + "]") if kept else ""
    return re.sub(r"\s*\[([^\]]*)\]\s*$", trim, description or "").strip()


def _catalog_preps():
    """Active prep services, keyed for matching.

    Indexed BOTH by full name and by base service, so a form term matches
    whether it names the variant or the family. Where several variants share a
    base, the base name is what the form shows — offering a researcher a choice
    between "[2 samples]" and "[3 samples]" asks them to price their own
    project.
    """
    import csv
    out, families = {}, {}
    path = ROOT.parent / "data" / "reference" / "services.csv"
    with open(path, encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            if row.get("active") != "1":
                continue
            if row["category"] not in ("LibraryPrep", "scRNAseq", "Spatial"):
                continue
            desc = row["description"]
            out.setdefault(_squash(desc), desc)
            base = base_service(desc)
            families.setdefault(_squash(base), base)
    # Base names win, so a matched term shows the family rather than one size.
    out.update(families)
    return out


def _squash(text):
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


CATALOG_PREPS = None


def canonical_prep(term):
    """The catalog's name for a library prep, or None if it is not a safe match.

    EXACT (squashed) matching only. The workbooks are full of near-misses —
    "NEBNext directional RNA library prep" could be the Ultra II prep or the
    rRNA-removal one, and the catalog carries both. Guessing would quietly put
    the wrong service on a submission, so anything short of an exact match is
    reported for a human to decide (doc 05 §21).
    """
    global CATALOG_PREPS, PREP_ALIASES
    if CATALOG_PREPS is None:
        CATALOG_PREPS = _catalog_preps()
    if PREP_ALIASES is None:
        PREP_ALIASES = _prep_aliases()
    key = _squash(term)
    hit = CATALOG_PREPS.get(key) or PREP_ALIASES.get(key)
    if hit:
        return hit
    # The form may name a variant the catalog prices differently — try the
    # service behind the form's own wording as well.
    base = _squash(base_service(term))
    return CATALOG_PREPS.get(base) or PREP_ALIASES.get(base)


def build_spec(app, surveyed):
    """One application's full field spec, plus a record of what was changed."""
    report = {"typos": [], "renamed_columns": [], "retired": [], "added": [],
              "unresolved_preps": []}

    # ── sample columns ──────────────────────────────────────────────────────
    columns = []
    for raw in surveyed["sample_columns"]:
        fixed, typo_changes = fix_typos(raw)
        report["typos"] += typo_changes
        canon = canonical_column(fixed)
        if canon != raw:
            report["renamed_columns"].append((raw, canon))
        columns.append(canon)

    # "Sample ID" only ever held 1, 2, 3... in the workbooks, and the table
    # already numbers its rows. Keeping both invites two different numbers for
    # the same sample.
    if "Sample ID" in columns:
        columns.remove("Sample ID")
        report["added"].append("Sample ID dropped — the row number is the sample number")

    # doc 05 §16 — experimental group everywhere but the two exemptions.
    # The hardcoded set is the original two exemptions; the flag lets a form
    # opt out without editing this file, which is where new ones will come from.
    if (app["slug"] not in NO_EXPERIMENTAL_GROUP
            and not app.get("no_experimental_group")):
        if "Experimental group" not in columns:
            # After the identifiers, before free-text remarks.
            pos = len(columns)
            for i, c in enumerate(columns):
                if c.lower().startswith("remarks"):
                    pos = i
                    break
            columns.insert(pos, "Experimental group")
            report["added"].append("Experimental group (sample column)")

    # A per-application header rename. CANONICAL_COLUMNS is platform-wide and
    # cannot express "this form asks less than the form it borrowed from":
    # Illumina scRNA-seq takes fixed cells only, so half of 10X's
    # "Fresh: ... ; Fixed: ..." header is a question its researchers cannot
    # answer.
    for before, after in (app.get("rename_columns") or {}).items():
        if before in columns:
            columns[columns.index(before)] = after
            report["renamed_columns"].append((before, after))
        else:
            raise SystemExit(
                f"{app['slug']}: rename_columns expects a column {before!r} "
                f"that is not in this table. The layout it borrows from has "
                f"changed; fix the registry rather than leaving a dead rule.")

    # Columns the workbook never had. The Q/Q workbook asks only for a name and
    # remarks, but the service IS measuring, so the researcher must be able to
    # state what they already measured and on what.
    # An entry is either a name - landing before Remarks, where anything the
    # table did not think to ask already goes - or dict(column=, after=) when
    # the column belongs somewhere specific. CLA's Organism identifies the
    # sample, so it sits with the name, not with the measurements.
    for col in app.get("add_columns", []):
        name = col if isinstance(col, str) else col["column"]
        after = None if isinstance(col, str) else col.get("after")
        if name in columns:
            continue
        if after is not None:
            if after not in columns:
                raise SystemExit(
                    f"{app['slug']}: add_columns puts {name!r} after {after!r}, "
                    f"which is not a column of this table. The layout it "
                    f"borrows from has changed; fix the registry rather than "
                    f"leaving a dead rule.")
            pos = columns.index(after) + 1
        else:
            pos = next((i for i, c in enumerate(columns)
                        if c.lower().startswith("remarks")), len(columns))
        columns.insert(pos, name)
        report["added"].append(f"column added: {name}")

    for drop in app.get("drop_columns", []):
        if drop in columns:
            columns.remove(drop)
            report["added"].append(f"column dropped: {drop}")

    # Remarks last on every table: somewhere to say the thing the form did not
    # think to ask. Always optional.
    if "Remarks" not in columns:
        columns.append("Remarks")
        report["added"].append("Remarks (sample column)")

    # ── vocabularies ────────────────────────────────────────────────────────
    vocab = {}
    for name, values in surveyed["setting"].items():
        if name in DROP_SETTING_COLUMNS:
            report["retired"] += [(v, "MiSeq decommissioned — column dropped")
                                  for v in values]
            continue
        kept, dropped = clean_vocabulary(values)
        report["retired"] += dropped
        if kept:
            vocab[name] = kept

    # ── choice fields ───────────────────────────────────────────────────────
    choices = []
    for c in surveyed["choice_fields"]:
        label, typo_changes = fix_typos(c["label"])
        report["typos"] += typo_changes
        if label:
            choices.append({"label": label, "source": c["source"]})

    # ── decisions that come from the registry, not the workbook ─────────────
    # The QC panel carries its OWN kit lists and says so: "the workbook's
    # Setting sheet still lists it; this list wins." The surveyed columns it
    # overrides were still being shipped beside it, so the page carried three
    # kits the lab no longer offers - Broad range RNA, Genomic DNA and a High
    # Sensitivity D5000 DNA that never existed. Nothing read them, which is
    # exactly why nobody noticed. Dropped at the source (Nitsan, 2026-10-18:
    # "just want to make sure users can't see and chose genomic and other").
    if app.get("qc_panel"):
        for key in ("Qubit", "Tapestation", "TapeStation"):
            vocab.pop(key, None)

    if app.get("no_sequencing"):
        for key in ("LibraryPrep", "FlowCell", "RunMode", "Run#", "Nextseq",
                    "RunType", "Instrument"):
            vocab.pop(key, None)
    elif app.get("no_flowcell"):
        # Keeps its library prep; the NextSeq run settings do not apply.
        for key in ("FlowCell", "RunMode", "Run#", "Nextseq", "RunType"):
            vocab.pop(key, None)
        report["added"].append("NextSeq run settings removed — not a NextSeq run")
        report["added"].append("sequencing choices removed — not a sequencing service")
    elif app.get("no_library_prep"):
        vocab.pop("LibraryPrep", None)
        report["added"].append("library prep removed — the researcher supplies the library")

    if app["slug"] in FORM_PREPS and not app.get("no_sequencing"):
        before = vocab.get("LibraryPrep", [])
        vocab["LibraryPrep"] = list(FORM_PREPS[app["slug"]])
        dropped = [t for t in before if t not in vocab["LibraryPrep"]]
        if dropped:
            report["added"].append(
                f"library preps pruned: dropped {', '.join(dropped)}")

    swap = app.get("replace_preps") or {}
    if swap and vocab.get("LibraryPrep"):
        out = []
        for term in vocab["LibraryPrep"]:
            if term in swap:
                out.extend(swap[term])
                report["added"].append(
                    f"{term!r} split into {len(swap[term])} named kits")
            else:
                out.append(term)
        vocab["LibraryPrep"] = out

    for extra in app.get("extra_preps", []):
        if extra not in vocab.get("LibraryPrep", []):
            vocab.setdefault("LibraryPrep", []).append(extra)
            report["added"].append(f"library prep: {extra}")

    if app.get("library_kits"):
        vocab["LibraryPrep"] = [k["label"] for k in app["library_kits"]]
        report["added"].append("Spatial kit list replaces the workbook's (doc 05 §17)")
    if app.get("extraction"):
        kind = app["extraction"]
        if kind == "both":
            # Keyed by nucleic acid so the form can ask which, then filter.
            vocab["ExtractionByType"] = {"DNA": EXTRACTION_SERVICES["dna"],
                                         "RNA": EXTRACTION_SERVICES["rna"]}
        else:
            vocab["ExtractionService"] = EXTRACTION_SERVICES[kind]
        report["added"].append(
            f"{app['extraction'].upper()} extraction services (doc 05 §11)")
    if app.get("library_types"):
        vocab["LibraryType"] = app["library_types"]
        vocab["Region"] = app["regions"]

    # Show the name the QUOTE uses, so a quote import matches and staff read one
    # name everywhere (D6). Unresolved terms keep the workbook wording and are
    # listed in the build report rather than being guessed at.
    if vocab.get("LibraryPrep") and not app.get("library_kits"):
        resolved, kept = [], []
        for term in vocab["LibraryPrep"]:
            canon = canonical_prep(term)
            if canon and canon != term:
                report["renamed_columns"].append((term, canon))
                resolved.append(canon)
            elif canon:
                resolved.append(canon)
            elif term in NEEDS_CATALOG_ENTRY:
                report.setdefault("needs_catalog", []).append(term)
                resolved.append(term)
            else:
                kept.append(term)
                resolved.append(term)
        vocab["LibraryPrep"] = resolved
        if kept:
            report["unresolved_preps"] = kept

    # The flow-cell list comes from the catalog wherever the form had one at
    # all. The workbook's own list stays in the spec only as evidence of what
    # was replaced; nothing renders it.
    if vocab.get("Nextseq") or vocab.get("RunType"):
        vocab["FlowCell"] = catalog_flowcell_options()
        report["added"].append(
            f"{len(vocab['FlowCell'])} flow cells from the catalog "
            f"(the workbook listed {len(vocab.get('Nextseq') or vocab.get('RunType', []))})")
        vocab.pop("Nextseq", None)
        vocab.pop("RunType", None)

    # Nitsan, 2026-08-16. Some applications have a read configuration fixed by
    # the kit, so the researcher is being asked to choose something they cannot
    # choose. 10X libraries are read at a set length on a 100-cycle kit; the
    # lab sets single/paired and the read structure from the chemistry, not
    # from a preference. Offering the full flow-cell list and an SE/PE dropdown
    # invites a wrong answer that staff then have to undo.
    cycles = app.get("flowcell_cycles")
    if cycles and vocab.get("FlowCell"):
        before = len(vocab["FlowCell"])
        # endswith, not a regex: every catalog label ends "<n> cycles",
        # and a substring match would let "300M 600 cycles" through a
        # search for 600.
        want = f"{cycles} cycles"
        vocab["FlowCell"] = [o for o in vocab["FlowCell"]
                             if o["label"].endswith(want)]
        if not vocab["FlowCell"]:
            raise SystemExit(
                f"{app['slug']}: flowcell_cycles={cycles} matched no catalog "
                f"flow cell. The list has {before} entries; check the wording.")
        report["added"].append(
            f"flow cells limited to {cycles} cycles "
            f"({len(vocab['FlowCell'])} of {before}) — fixed by the kit")

    if app.get("run_settings_from_kit"):
        vocab.pop("RunMode", None)
        report["added"].append(
            "run mode removed — single/paired follows the kit, set by the lab")

    return {
        "slug": app["slug"],
        "name": app["name"],
        "site": app.get("site"),
        "service_page": app.get("service_page"),
        "analysis": app.get("analysis"),
        "no_analysis_question": app.get("no_analysis_question", False),
        "no_sequencing": app.get("no_sequencing", False),
        "extraction": app.get("extraction"),
        "keep_own_table": app.get("keep_own_table", False),
        "primary_analysis": app.get("primary_analysis"),
        "protocol_choice": app.get("protocol_choice"),
        "qc_services": app.get("qc_services"),
        "cosmx_addon": app.get("cosmx_addon"),
        "routing": routing_for(app["slug"]),
        # Where DNA/RNA extraction can actually be done, taken from the
        # extraction application's OWN routing - so blanking a lab in
        # routing.csv both removes it from the extraction form's dropdown and
        # teaches every other form's warning where to send people. One fact,
        # one place (doc 05 §18.1 rule 12).
        "extraction_labs": [r["lab"] for r in routing_for("extraction")],
        "addresses": {l["label"]: {"lines": l.get("address", []),
                                   "phone": l.get("phone", "")}
                      for l in LABS},
        "quant_column": QUANT_COLUMN,
        "quant_options": QUANT_OPTIONS,
        "group": GROUP_OF.get(app["slug"], "transcriptomics"),
        "columns": columns,
        # doc 05 §11.2 — the shared extraction table, unless a form needs its
        # own. CLA extracts from cell lines only, so "tissue weight" is a
        # column nobody can fill.
        "extraction_columns": (app.get("extraction_columns") or EXTRACTION_COLUMNS
                               if app.get("extraction") else None),
        # Where only one extraction service exists, asking which is a dropdown
        # with one answer. Ask Yes/No and stop.
        "extraction_no_kit": app.get("extraction_no_kit", False),
        # An extraction already includes QC, so the QC question is
        # withdrawn while extraction is wanted rather than asking for
        # something the researcher is getting anyway.
        "qc_with_extraction": app.get("qc_with_extraction", False),
        # A per-sample "which instrument" column, added only when more than
        # one instrument is ordered (doc 05 §16.8).
        "run_on_column": app.get("run_on_column"),
        # Columns whose answers are a fixed list. The page renders these as a
        # dropdown instead of free text; nothing else in the payload changes.
        "column_options": app.get("column_options"),
        # A hyphen in a sample name, for a form whose samples never reach an
        # Illumina sample sheet. Everything else in the naming rule stands.
        "name_allows_hyphen": bool(app.get("name_allows_hyphen")),
        # Facts about the pool as a whole, above the sample table (doc 05 §16.10).
        "pool_fields": app.get("pool_fields"),
        # Read lengths asked directly, replacing Run mode (doc 05 §16.12).
        # Platform-wide, so it is passed to every form; the page renders it
        # only where Run mode would have been asked.
        "read_lengths": app.get("read_lengths", READ_LENGTHS),
        # doc 05 §18.1 rule 5 does not apply where the same name is legitimate.
        "allow_duplicate_names": app.get("allow_duplicate_names", False),
        "qc_panel": app.get("qc_panel"),
        "no_qc": app.get("no_qc", False),
        "no_flowcell": app.get("no_flowcell", False),
        "extraction_always": app.get("extraction_always", False),
        # Which kits are sequenced, derived from what each kit says it is.
        "sequenced_kits": [k["label"] for k in (app.get("library_kits") or [])
                           if k.get("technology", "sequencing") == "sequencing"] or None,
        "sample_library_types": app.get("sample_library_types"),
        # Cells or nuclei — one answer for the whole submission, asked directly
        # above the table it describes (Nitsan, 2026-08-17).
        # doc 05 §9 — Olink's analysis question is not "any analysis?" but
        # "the advanced analysis?", because the initial pass is part of the
        # service. Wording lives in the registry; the default is unchanged.
        "analysis_label": app.get("analysis_label"),
        "analysis_always_fields": app.get("analysis_always_fields", False),
        "sample_material": (dict(label="Are you submitting cells or nuclei?",
                                 options=["Cells", "Nuclei"])
                            if app.get("sample_material") else None),
        "choices": choices,
        "vocabularies": vocab,
        "report": report,
    }


def all_specs():
    """Every published application, keyed by slug."""
    by_name = {}
    for path in workbooks():
        by_name[Path(path).name] = survey(path)

    specs, missing = [], []
    for app in published():
        wb = app.get("workbook") or app.get("layout_from")
        surveyed = by_name.get(Path(wb).name) if wb else None
        if surveyed is None:
            missing.append(app["slug"])
            continue
        specs.append(build_spec(app, surveyed))
    return specs, missing


if __name__ == "__main__":
    specs, missing = all_specs()
    if missing:
        print(f"NO SOURCE WORKBOOK: {missing}")
    print(f"{len(specs)} application specs\n")
    tot = {"typos": 0, "renamed_columns": 0, "retired": 0, "added": 0}
    for s in specs:
        r = s["report"]
        for k in tot:
            tot[k] += len(r[k])
        print(f"{s['slug']:<26} cols={len(s['columns']):<2} "
              f"vocab={len(s['vocabularies']):<2} "
              f"typos={len(r['typos']):<2} renamed={len(r['renamed_columns']):<2} "
              f"retired={len(r['retired']):<3} added={len(r['added'])}")
    print(f"\ntotals: {tot}")
