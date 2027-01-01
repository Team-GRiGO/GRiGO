"""Run from the repo root. Generate both OpenAPI contracts and the shared schema."""

import sys, json, os
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(root),
    str(root / "apps/control-api"),
    str(root / "apps/runtime-api"),
]
os.environ["GRIGO_ROLE"] = "all"
from main import app as control
from runtime import app as runtime
from packages.sitespec import Landing, A, B
from packages.local import CANDIDATE_HASH
from packages.visits import Event

for name, schema in [
    ("control", control.openapi()),
    ("runtime", runtime.openapi()),
    ("landing", Landing.model_json_schema()),
    (
        "requests",
        dict(
            generate=dict(prompt=A["prompt"]),
            edit=dict(
                revision=1,
                spec=A["spec"],
                request="제목을 더 짧게 바꿔줘.",
                selected=A["spec"]["blocks"][0]["id"],
            ),
            event=Event(
                consent=True,
                eventId="e-7f3a",
                visitorId="v-19c2",
                releaseId="v1",
                type="seen",
                blockId="intro",
            ).model_dump(exclude_unset=True),
            collect=dict(collect=False),
            saveDraft=dict(jobId=A["jobId"], revision=1, spec=A["spec"], version=1),
            publishA=dict(jobId=A["jobId"], revision=1, spec=A["spec"]),
            confirmedPublishA={
                "jobId": A["jobId"],
                "revision": 1,
                "spec": A["spec"],
                "baseRelease": "a-7c1e",
            },
            confirmedEdit={
                "revision": 1,
                "spec": A["spec"],
                "request": "제목을 더 짧게 바꿔줘.",
                "baseRelease": "a-7c1e",
            },
            publishB=dict(
                proposalId=B["proposalId"],
                baseRelease=B["baseRelease"],
                candidateHash=CANDIDATE_HASH,
            ),
        ),
    ),
]:
    p = (
        root
        / ("fixtures" if name == "requests" else "packages/contracts")
        / (name + ".json")
    )
    p.parent.mkdir(exist_ok=True)
    text = json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if "--check" in sys.argv:
        if p.read_text(encoding="utf8") != text:
            raise SystemExit(f"Drift: {name}")
    else:
        p.write_text(text, encoding="utf8")
