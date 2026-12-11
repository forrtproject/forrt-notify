import re

_NAMES = r"api(?:_|-|%5F|%2D)?key|key|token|access_token|mailto|secret|password|sig|signature|auth"
_PARAM = re.compile(rf"(?<![A-Za-z0-9])({_NAMES})=[^&\s'\"]+", re.IGNORECASE)
_BEARER = re.compile(r"\bBearer\s+[\w\-.~+/]+=*", re.IGNORECASE)
_USERINFO = re.compile(r"(?<=//)[^/@\s]+@")
_EMAIL = re.compile(r"[\w.+-]+(?:@|%40)[\w-]+(?:\.[\w-]+)+", re.IGNORECASE)


def redact_secrets(text: str) -> str:
    text = _USERINFO.sub("***@", text)
    text = _PARAM.sub(lambda m: f"{m.group(1)}=***", text)
    text = _BEARER.sub("Bearer ***", text)
    return _EMAIL.sub("***", text)


def redact(text: str, limit: int = 500) -> str:
    return " ".join(redact_secrets(text).split())[:limit]
