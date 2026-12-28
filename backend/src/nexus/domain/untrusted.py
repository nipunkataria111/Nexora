"""The ONE way untrusted text reaches a model (pure). Upstream workflow data and human answers are both wrapped as

    <untrusted-data key="...">
    ...content...
    </untrusted-data>

and the content can never contain the delimiter itself: any `<untrusted-data` / `</untrusted-data` sequence (any case, with or
without spaces before the name) is neutralised, so data cannot close the block early and make its own text look like
instructions. Wrapping is a defence in depth, not a guarantee that a model will ignore instructions inside data;
system/developer instructions are never built from this content."""

import re

TAG = "untrusted-data"
_BREAKOUT = re.compile(r"<(\s*/?\s*)(untrusted-data)", re.IGNORECASE)
_SAFE_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")


def neutralise(content: str) -> str:
    return _BREAKOUT.sub(lambda m: f"&lt;{m.group(1)}{m.group(2)}", content)


def wrap(key: str, content: str) -> str:
    if not _SAFE_KEY.match(key):
        raise ValueError("untrusted-data key must be a plain identifier")
    return f'<{TAG} key="{key}">\n{neutralise(content)}\n</{TAG}>'
