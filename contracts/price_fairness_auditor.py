# v0.2.16
# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }
from genlayer import *

import json
import typing
from dataclasses import dataclass

# PriceFairnessAuditor - a reusable GenLayer primitive.
#
# Given a set of live web sources that all list a price for the same
# reference item, plus a natural-language criteria describing what counts
# as an anomalous or fraudulent price, a decentralized LLM jury renders a
# verdict: FAIR, SUSPICIOUS, or FRAUDULENT.
#
# This is a generic primitive: the caller supplies the item, the sources,
# and the fairness criteria. Other builders can plug it into anti price
# gouging tools, dropshipping/resale audits, marketplace listing checks,
# or comparing a live listing against a reference price band.


@allow_storage
@dataclass
class PriceAudit:
    reference_label: str
    source_urls: str          # JSON-encoded list[str] of the audited sources
    criteria: str
    verdict: str               # FAIR | SUSPICIOUS | FRAUDULENT
    confidence: bigint         # 0..100
    outlier_source_index: bigint   # 0-based index into source_urls, or 999 if none
    reason: str


def _norm_verdict(raw: typing.Any) -> str:
    v = str(raw or "").strip().upper()
    if "FRAUD" in v:
        return "FRAUDULENT"
    if "SUSPIC" in v:
        return "SUSPICIOUS"
    if "FAIR" in v:
        return "FAIR"
    return "SUSPICIOUS"


def _band(raw_confidence: typing.Any) -> int:
    try:
        c = int(raw_confidence)
    except Exception:
        c = 0
    c = max(0, min(100, c))
    return 0 if c < 35 else (1 if c < 80 else 2)


def _norm_outlier_index(raw_index: typing.Any, source_count: int) -> int:
    # 999 is the sentinel meaning "no single source stands out".
    try:
        idx = int(raw_index)
    except Exception:
        return 999
    if idx < 0 or idx >= source_count:
        return 999
    return idx


def _clean_json_text(raw: str) -> str:
    t = str(raw or "").strip()
    if t.startswith("```"):
        t = t.strip("`")
        if t.lower().startswith("json"):
            t = t[4:]
    return t.strip()


class Contract(gl.Contract):
    audits: TreeMap[str, PriceAudit]
    next_id: bigint

    def __init__(self):
        self.next_id = bigint(0)

    @gl.public.write
    def audit(
        self,
        item_urls: DynArray[str],
        reference_label: str,
        criteria: str,
    ) -> None:
        urls_list = [str(u).strip() for u in item_urls]

        if len(urls_list) < 2:
            raise gl.vm.UserError("item_urls must contain at least 2 URLs")

        for u in urls_list:
            if not (u.startswith("http://") or u.startswith("https://")):
                raise gl.vm.UserError(
                    "every url in item_urls must start with http:// or https://"
                )

        ref = str(reference_label or "").strip()
        if not ref:
            raise gl.vm.UserError("reference_label must not be empty")

        crit = str(criteria or "").strip()
        if not crit:
            raise gl.vm.UserError("criteria must not be empty")

        source_count = len(urls_list)

        def leader_fn():
            pages: list[str] = []
            for u in urls_list:
                try:
                    page = gl.nondet.web.render(u, mode="text")
                    text = (page or "")[:3500]
                except Exception:
                    text = ""
                pages.append(text)

            sources_block_parts = []
            for idx in range(source_count):
                label = pages[idx] if pages[idx] else "[UNREADABLE]"
                sources_block_parts.append(
                    "SOURCE " + str(idx) + ": " + urls_list[idx] + "\n"
                    + label + "\n---"
                )
            sources_block = "\n".join(sources_block_parts)

            prompt = (
                "You are an impartial pricing fairness auditor for a "
                "decentralized marketplace.\n\n"
                "ITEM UNDER AUDIT: " + ref + "\n\n"
                "CRITERIA FOR WHAT COUNTS AS SUSPICIOUS OR FRAUDULENT PRICING:\n"
                + crit + "\n\n"
                "NUMBER OF SOURCES: " + str(source_count) + "\n\n"
                + sources_block + "\n\n"
                "Rules:\n"
                "- FAIR: no source is a meaningful outlier under the given "
                "criteria.\n"
                "- SUSPICIOUS: ambiguous, borderline signals, or one source "
                "is a moderate outlier.\n"
                "- FRAUDULENT: at least one source clearly violates the "
                "criteria (extreme price outlier, fake-discount pattern, or "
                "another clear fraud signal).\n"
                "- If a source is marked [UNREADABLE], do not treat the "
                "missing data itself as fraud. If this makes a fair "
                "comparison impossible, respond SUSPICIOUS with low "
                "confidence and explain why in reason.\n"
                "- outlier_source_index must be the 0-based index of the "
                "single most anomalous source, or 999 if no specific "
                "source stands out.\n\n"
                "Respond ONLY as JSON, no markdown fences, no extra text:\n"
                '{"verdict":"FAIR"|"SUSPICIOUS"|"FRAUDULENT",'
                '"confidence":<integer 0-100>,'
                '"outlier_source_index":<integer>,'
                '"reason":"<one or two sentences>"}'
            )

            res = gl.nondet.exec_prompt(prompt, response_format="json")

            if isinstance(res, dict):
                parsed = res
            else:
                cleaned = _clean_json_text(str(res))
                try:
                    parsed = json.loads(cleaned)
                except Exception:
                    parsed = {}

            verdict = _norm_verdict(parsed.get("verdict"))
            try:
                confidence = int(parsed.get("confidence", 0))
            except Exception:
                confidence = 0
            confidence = max(0, min(100, confidence))
            outlier_idx = _norm_outlier_index(
                parsed.get("outlier_source_index"), source_count
            )
            reason = str(parsed.get("reason", "")).strip()[:400]
            if not reason:
                reason = "No rationale provided."

            return json.dumps(
                {
                    "verdict": verdict,
                    "confidence": confidence,
                    "outlier_source_index": outlier_idx,
                    "reason": reason,
                },
                sort_keys=True,
            )

        def validator_fn(leader_res: typing.Any) -> bool:
            if not isinstance(leader_res, gl.vm.Return):
                return False
            try:
                leader = json.loads(leader_res.calldata)
            except Exception:
                return False

            try:
                mine = json.loads(leader_fn())
            except Exception:
                return False

            leader_verdict = _norm_verdict(leader.get("verdict"))
            mine_verdict = _norm_verdict(mine.get("verdict"))
            if leader_verdict != mine_verdict:
                return False

            if _band(leader.get("confidence")) != _band(mine.get("confidence")):
                return False

            if leader_verdict != "FAIR":
                leader_idx = _norm_outlier_index(
                    leader.get("outlier_source_index"), source_count
                )
                mine_idx = _norm_outlier_index(
                    mine.get("outlier_source_index"), source_count
                )
                if leader_idx != mine_idx:
                    return False

            return True

        raw = gl.vm.run_nondet_unsafe(leader_fn, validator_fn)
        payload = json.loads(raw)

        rid = str(self.next_id)
        self.audits[rid] = PriceAudit(
            reference_label=ref,
            source_urls=json.dumps(urls_list),
            criteria=crit,
            verdict=_norm_verdict(payload.get("verdict")),
            confidence=bigint(
                max(0, min(100, int(payload.get("confidence", 0))))
            ),
            outlier_source_index=bigint(
                _norm_outlier_index(
                    payload.get("outlier_source_index"), source_count
                )
            ),
            reason=str(payload.get("reason", "")).strip()[:400]
            or "No rationale provided.",
        )
        self.next_id = self.next_id + bigint(1)

    @gl.public.view
    def get_audit(self, audit_id: str) -> str:
        if audit_id not in self.audits:
            raise gl.vm.UserError("audit not found")
        a = self.audits[audit_id]
        return json.dumps(
            {
                "id": audit_id,
                "reference_label": a.reference_label,
                "source_urls": json.loads(a.source_urls),
                "criteria": a.criteria,
                "verdict": a.verdict,
                "confidence": int(a.confidence),
                "outlier_source_index": int(a.outlier_source_index),
                "reason": a.reason,
            }
        )

    @gl.public.view
    def get_all_audits(self) -> str:
        out = []
        for i in range(int(self.next_id)):
            rid = str(i)
            if rid in self.audits:
                out.append(json.loads(self.get_audit(rid)))
        return json.dumps(out)

    @gl.public.view
    def get_count(self) -> int:
        return int(self.next_id)
