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


class Contract(gl.Contract):
    audits: TreeMap[str, PriceAudit]
    next_id: bigint

    def __init__(self):
        self.next_id = bigint(0)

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
