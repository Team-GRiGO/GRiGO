"""AI owns this pure boundary. No network or credentials in mock mode."""

import json
from copy import deepcopy
from packages.sitespec import A, Landing


def generate(prompt: str) -> dict:
    if not prompt.strip():
        raise ValueError("empty prompt")
    if prompt == "mock:fail":
        raise RuntimeError("simulated provider failure")
    spec = deepcopy(A["spec"])
    if prompt != A["prompt"]:
        spec["blocks"][0]["text"] = prompt.strip()[:60]
        spec["blocks"][2]["text"] = "소개 내용을 직접 편집해 주세요."
    return Landing.model_validate(spec).model_dump(exclude_none=True)


if __name__ == "__main__":
    import sys

    print(
        json.dumps(
            generate(" ".join(sys.argv[1:]) or A["prompt"]),
            ensure_ascii=False,
            indent=2,
        )
    )
