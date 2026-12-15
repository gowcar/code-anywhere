"""Build a provider-neutral model catalog from native OpenCode discovery."""
import re

PROVIDERS = {"openai": "Codex 订阅", "COMPASS_DQP": "Compass DQP", "COMPASS_SQP": "Compass SQP",
             "deepseek": "DeepSeek 官网", "yard": "Yard"}
ORDER = {name: i for i, name in enumerate(PROVIDERS)}
FAMILIES = [
    ("fable", "sota", "Fable", r"^claude-fable-(\d+(?:-\d+)?)"),
    ("gpt-flagship", "sota", "GPT 旗舰", r"^gpt-(\d+(?:\.\d+)?)-(?:astra|pro)(?:-|$)"),
    ("gpt-sol", "work", "GPT Sol", r"^gpt-(\d+(?:\.\d+)?)-sol(?:-|$)"),
    ("opus", "work", "Claude Opus", r"^claude-opus-(\d+(?:-\d+)?)"),
    ("deepseek-pro", "work", "DeepSeek Pro", r"^deepseek-v(\d+(?:\.\d+)?)-pro(?:-|$)"),
    ("gpt-56", "daily", "GPT 5.6", r"^gpt-(5\.6)(?:-|$)"),
    ("sonnet", "daily", "Claude Sonnet", r"^claude-sonnet-(\d+(?:-\d+)?)"),
    ("deepseek-flash", "daily", "DeepSeek Flash", r"^deepseek-v(\d+(?:\.\d+)?)-flash(?:-|$)"),
]
TIERS = [{"id": "sota", "name": "顶级 SOTA", "subtitle": "Fable · GPT 旗舰", "mark": "01"},
         {"id": "work", "name": "日常工作主力", "subtitle": "GPT Sol · Opus · DeepSeek Pro", "mark": "02"},
         {"id": "daily", "name": "其他日常模型", "subtitle": "GPT 5.6 · Sonnet · DeepSeek Flash", "mark": "03"}]
DEFAULT_PROFILE = {"common": ["gpt-flagship", "gpt-sol", "opus", "deepseek-pro"], "providers": {}, "view": "tiers"}


def normalized(identifier):
    return re.sub(r"(?:-official|-ais|-aqp|-ultrafast|-fast|@\d+|-\d{4,8})+$", "", identifier.lower())


def classify(identifier):
    raw = normalized(identifier)
    # GPT 5.6 stays in the user's daily tier even when its API ID ends in Sol.
    families = sorted(FAMILIES, key=lambda f: f[0] != "gpt-56")
    for key, tier, label, pattern in families:
        match = re.search(pattern, raw)
        if match:
            version = tuple(int(x) for x in re.split(r"[.-]", match[1]))
            return key, tier, label, version
    return "other:" + raw, "other", identifier, (0,)


def model_catalog(models, *, deepseek_ready=False):
    groups = {}
    seen = set()
    for model in models:
        provider = model.get("providerID")
        if provider not in PROVIDERS:
            continue
        identifier = model.get("id")
        if not isinstance(identifier, str) or (provider, identifier) in seen:
            continue
        seen.add((provider, identifier))
        logical = identifier
        if identifier in {"deepseek-flash", "deepseek-pro"}:
            named_version = re.search(r"v(\d+(?:\.\d+)?)", model.get("name", ""), re.I)
            if named_version:
                logical = "deepseek-v" + named_version[1] + "-" + identifier.split("-")[-1]
        key, tier, label, version = classify(logical)
        canonical = normalized(logical)
        group = groups.setdefault(key, {"key": key, "tier": tier, "name": label, "versions": {}})
        entry = group["versions"].setdefault(canonical, {"id": canonical, "name": canonical,
                                                         "order": version, "providers": {}})
        choice = {"id": provider, "name": PROVIDERS[provider], "modelID": identifier,
                  "ready": provider != "deepseek" or deepseek_ready}
        previous = entry["providers"].get(provider)
        # Prefer an exact stable route over its official/date/speed aliases.
        if previous is None or (identifier.lower() != canonical, len(identifier)) < (previous["modelID"].lower() != canonical, len(previous["modelID"])):
            entry["providers"][provider] = choice
    result = []
    for group in groups.values():
        versions = sorted(group["versions"].values(), key=lambda v: (v["order"], v["id"]), reverse=True)
        for entry in versions:
            entry.pop("order")
            entry["providers"] = sorted(entry["providers"].values(), key=lambda x: ORDER[x["id"]])
        group["versions"] = versions
        result.append(group)
    order = {f[0]: i for i, f in enumerate(FAMILIES)}
    result.sort(key=lambda g: (order.get(g["key"], 100), g["name"].lower()))
    return {"tiers": TIERS, "models": result, "providers": [{"id": k, "name": v} for k, v in PROVIDERS.items()],
            "source_count": len(seen)}
