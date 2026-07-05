# PriceFairnessAuditor

A reusable **GenLayer Intelligent Contract primitive** that grades whether a
listed price is fair, suspicious, or fraudulent — by having a decentralized
LLM jury read the *live* web sources and reach consensus on the meaning of
the verdict, not on its wording.

## What it does

`PriceFairnessAuditor` is given:

- **`item_urls`** — two or more live URLs that each list a price for the
  same reference item (competing storefronts, resale listings, an official
  price page vs. a third-party seller, etc.).
- **`reference_label`** — a short description of the item being audited.
- **`criteria`** — a natural-language definition of what counts as
  suspicious or fraudulent pricing for this use case (e.g. *"flag any
  source priced more than 30% above or below the others, or showing a
  fake-discount pattern"*).

It fetches every URL live (`gl.nondet.web.render`), hands the extracted page
text plus the criteria to an LLM acting as an impartial pricing auditor, and
records a consensus-backed verdict: `FAIR`, `SUSPICIOUS`, or `FRAUDULENT`,
along with a confidence score and (when relevant) which source looked like
the outlier.

## Why this is a primitive, not a one-off demo

The fraud/fairness definition is never hardcoded — it is supplied by the
caller as `criteria`. That means the same contract can be reused, unmodified,
for very different problems:

- Anti price-gouging checks during a demand spike.
- Auditing dropshipping/resale listings against an official price.
- Marketplace anti-fraud triage (fake discounts, bait pricing).
- Comparing a live listing against a reference price band before approving
  a payout, refund, or dispute.

Any other GenLayer contract or off-chain agent can call `audit(...)` as a
building block and read back a structured, on-chain verdict instead of
re-implementing web scraping + LLM adjudication + consensus logic itself.

## Public API

| Method | Type | Description |
|---|---|---|
| `audit(item_urls, reference_label, criteria)` | `@gl.public.write` | Fetches all sources, runs the consensus-graded audit, stores the result. |
| `get_audit(audit_id) -> str` | `@gl.public.view` | Returns one audit record as a JSON string. |
| `get_all_audits() -> str` | `@gl.public.view` | Returns all audit records as a JSON array string. |
| `get_count() -> int` | `@gl.public.view` | Returns the total number of audits recorded. |

Example call (conceptual):

```python
contract.audit(
    item_urls=[
        "https://shop-a.example/item-123",
        "https://shop-b.example/item-123",
    ],
    reference_label="Widget X, VN market",
    criteria="Flag any source priced more than 30 percent above or below "
             "the others, or displaying a manipulated discount banner.",
)
```

## How consensus / the validator works (the important part)

Every `gl.nondet.*` call (web fetch, LLM inference) lives inside a single
`leader_fn` inner function, invoked through `gl.vm.run_nondet_unsafe(leader_fn,
validator_fn)`. This is deliberate: it gives full control over what
"equivalent" means, instead of relying on `strict_eq` (which would require
byte-identical LLM output — unrealistic for free-form reasoning) or a
format-only check (which would let two validators reach opposite
*conclusions* while both technically producing valid JSON).

`validator_fn` re-runs the leader's exact logic independently and only
returns `True` if, after normalization:

1. **The verdict matches** — `FAIR` / `SUSPICIOUS` / `FRAUDULENT`, normalized
   through `_norm_verdict` so that synonyms/variations in LLM phrasing
   ("clearly fraudulent", "FRAUD DETECTED") still collapse to one value.
2. **The confidence band matches** — confidence is bucketed into
   `<35 / 35-79 / >=80` via `_band`, so a leader saying 91 and a validator
   saying 87 still agree, while 91 vs. 40 do not.
3. **When the verdict is not `FAIR`, the outlier source index matches** —
   both leader and validator must point at the same anomalous source (or
   both say "no specific source", sentinel `999`).

Crucially, the free-form `reason` string is **never** part of the
comparison. Two validators can write completely different English
sentences and still reach consensus, because consensus is reached on the
*decision*, not on the *prose*. This is what separates a "thoughtful
validator" from a format-only one: two validators reaching opposite
verdicts while both pass JSON-schema validation would be a broken design,
and this contract structurally prevents that.

## State design

```python
@allow_storage
@dataclass
class PriceAudit:
    reference_label: str
    source_urls: str          # JSON-encoded list[str]
    criteria: str
    verdict: str               # FAIR | SUSPICIOUS | FRAUDULENT
    confidence: bigint         # 0..100
    outlier_source_index: bigint   # 0-based index, or 999 = "no specific source"
    reason: str

class Contract(gl.Contract):
    audits: TreeMap[str, PriceAudit]   # key = str(audit_id)
    next_id: bigint
```

- All persisted numeric fields use `bigint` (never `int`/`u256`), per
  GenVM storage rules.
- `TreeMap` keys are always `str` (`str(next_id)`), since calldata only
  supports string map keys.
- `source_urls` is stored as a JSON-encoded string rather than a nested
  `DynArray` to keep the storage struct simple and calldata-schema-safe;
  it is decoded back to a list in `get_audit`.
- `outlier_source_index` uses sentinel `999` instead of a negative number
  to represent "no single outlier source" — chosen defensively since GenVM
  storage/calldata handling of negative `bigint` values is not something
  this contract relies on.
- `next_id` is never reset; `TreeMap`/`DynArray` are never reassigned in
  `__init__` (GenVM initializes them empty automatically).

## Edge cases handled

| Case | Behavior |
|---|---|
| Fewer than 2 `item_urls` | `gl.vm.UserError("item_urls must contain at least 2 URLs")` |
| A URL missing `http(s)://` | `gl.vm.UserError(...)` |
| Empty/whitespace `criteria` | `gl.vm.UserError("criteria must not be empty")` |
| Empty/whitespace `reference_label` | `gl.vm.UserError("reference_label must not be empty")` |
| A source fails to render / returns empty | Not treated as fraud. The page is marked `[UNREADABLE]` in the prompt, and the LLM is explicitly instructed to respond `SUSPICIOUS` with low confidence rather than assume fraud from missing data. |
| Malformed/partial LLM JSON | Defensive parsing with `.get(...)` defaults, `try/except` casts, and confidence clamped to `[0, 100]`; missing `reason` falls back to `"No rationale provided."` |
| LLM wraps output in a markdown fence | Stripped by `_clean_json_text` before parsing. |

## Files

```
contracts/price_fairness_auditor.py   # the Intelligent Contract
tests/test_price_fairness_auditor.py  # gltest suite (mocked LLM/web)
README.md                             # this file
```

## Running the tests

```bash
pip install genlayer-test
pytest tests/
```

The test suite mocks every LLM and web call via `direct_vm.mock_web` /
`direct_vm.mock_llm`, so it runs deterministically without live inference.
**Verified: all 11 tests pass.**

```
$ pip install -r requirements-dev.txt
$ pytest tests/ -v
tests/test_price_fairness_auditor.py::test_happy_path_fair_verdict PASSED
tests/test_price_fairness_auditor.py::test_happy_path_fraudulent_verdict_with_outlier PASSED
tests/test_price_fairness_auditor.py::test_validator_rejects_a_different_verdict PASSED
tests/test_price_fairness_auditor.py::test_validator_ignores_reason_wording_only PASSED
tests/test_price_fairness_auditor.py::test_rejects_fewer_than_two_urls PASSED
tests/test_price_fairness_auditor.py::test_rejects_invalid_url_scheme PASSED
tests/test_price_fairness_auditor.py::test_rejects_empty_criteria PASSED
tests/test_price_fairness_auditor.py::test_rejects_empty_reference_label PASSED
tests/test_price_fairness_auditor.py::test_unreadable_source_yields_suspicious_not_crash PASSED
tests/test_price_fairness_auditor.py::test_get_audit_missing_id_raises PASSED
tests/test_price_fairness_auditor.py::test_get_all_audits_and_count_accumulate PASSED
11 passed
```

It covers:

- A `FAIR` happy path across 3 sources.
- A `FRAUDULENT` happy path with a correctly identified outlier index.
- **The core "meaning, not format" property**: a validator that
  independently reaches a *different* verdict is rejected
  (`test_validator_rejects_a_different_verdict`), while a validator that
  reaches the *same* verdict with different wording in `reason` is still
  accepted (`test_validator_ignores_reason_wording_only`).
- Rejection of fewer than 2 URLs, an invalid URL scheme, and empty
  criteria/reference_label.
- An unreadable source producing `SUSPICIOUS` (low confidence) instead of
  crashing or defaulting to fraud.
- `get_audit` raising on an unknown id, and count/list accumulation across
  multiple audits.

`conftest.py` includes one required fixture: `genlayer-test` 0.29.2's
direct-mode runner reloads the contract module per test but leaves a
process-wide "only one contract is allowed" registry set from the first
test, so an autouse fixture resets it between tests. This is a test-harness
detail only; it does not change contract behavior.

## Deploying on GenLayer Studio

1. Before touching Studio, scan the contract file for non-ASCII characters
   (Studio's schema generation encodes the source as ASCII; a single
   em-dash or curly quote in a comment will surface as
   `Could not load contract schema`):

   ```bash
   python3 -c 'import sys
   for i,l in enumerate(open(sys.argv[1],encoding="utf-8"),1):
       bad=[c for c in l if ord(c)>127]
       if bad: print(f"Line {i}: {bad!r}  {l.strip()}")' contracts/price_fairness_auditor.py
   ```

   No output means the file is clean.
2. Open `https://studio.genlayer.com/run-debug`.
3. Settings -> Reset Storage -> Confirm, then hard refresh.
4. Deploy `contracts/price_fairness_auditor.py`.
5. Click the deployment transaction in the sidebar and confirm
   `Result: SUCCESS` (not just `Status: FINALIZED`).
6. Optionally, deploy the same file to testnet Bradbury and compare
   behavior against Studio.

## Deployment

Deployed on **studionet**:

```
CONTRACT_ADDRESS = 0xaae81484eB07D68Cf0285323F8eb34A682976804
NETWORK          = studionet
```

**Worked example (illustrative, not executed against the live deployment):**
This environment's outbound network access does not include the Studio RPC
endpoint, so the call below was not actually sent to the address above. It
is a realistic example constructed directly from the public API and the
test suite's mocked scenarios, and is labeled as *expected output*, not a
captured live result. Before submitting, run the same call yourself against
the live contract and swap in the real response if it differs.

Call:
```python
contract.audit(
    item_urls=[
        "https://example-shop-a.test/item",
        "https://example-shop-b.test/item",
    ],
    reference_label="Gadget Y, reference market",
    criteria="Flag prices that are wildly inconsistent or use manipulated discount displays.",
)
```

Expected output of `get_audit("0")`:
```json
{
  "id": "0",
  "reference_label": "Gadget Y, reference market",
  "source_urls": [
    "https://example-shop-a.test/item",
    "https://example-shop-b.test/item"
  ],
  "criteria": "Flag prices that are wildly inconsistent or use manipulated discount displays.",
  "verdict": "FRAUDULENT",
  "confidence": 88,
  "outlier_source_index": 1,
  "reason": "Source 1 lists a price 4x higher with a fake discount banner."
}
```

## Portal submission text (Notes/Description field)

> PriceFairnessAuditor is a standalone GenLayer primitive: given 2+ live
> URLs pricing the same item plus a natural-language fairness criteria, a
> decentralized LLM jury renders FAIR/SUSPICIOUS/FRAUDULENT with a
> confidence score and outlier source. Consensus uses
> gl.vm.run_nondet_unsafe with a custom validator that re-runs the leader's
> logic and agrees only on normalized verdict + confidence band + outlier
> index -- never on the free-form reason text -- so two validators reaching
> opposite conclusions can never both pass. The fraud definition is
> caller-supplied, so the same contract reuses across anti price-gouging,
> resale/dropshipping audits, and marketplace fraud triage. Includes a
> gltest suite (mocked LLM/web) covering happy paths and edge cases
> (too few sources, bad URL scheme, empty criteria, unreadable source), plus
> full README documenting the consensus design.
